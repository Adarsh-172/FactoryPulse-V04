"""V0.5 LangGraph workflow, grounded answers, failures and HTTP integration."""
from __future__ import annotations

import http.client
import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from langchain_core.tools import StructuredTool

import server
from agent.graph import (
    FactoryPulseAgent,
    classify_intent,
    extract_machine_id,
    select_tool,
)
from agent.logger import ActionLogger
from agent.prompts import NO_DATA_MESSAGE
from agent.tools import MachineIdArgs

EXPECTED_STEPS = [
    "received_question",
    "intent_understood",
    "tool_selected",
    "tool_execution",
    "result_processed",
    "answer_generated",
    "workflow_complete",
]


@pytest.fixture()
def agent(tmp_path):
    return FactoryPulseAgent(log_db_path=str(tmp_path / "logs.sqlite"), use_llm=False)


@pytest.fixture()
def live_server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.ChatHandler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield port
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def request(port, method, path, body=None, headers=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        payload = response.read()
        return response.status, dict(response.getheaders()), payload
    finally:
        connection.close()


class FakeLLM:
    def __init__(self, reply="Grounded fake LLM answer.", fail=False):
        self.reply = reply
        self.fail = fail
        self.calls = []

    def invoke(self, messages):
        self.calls.append(messages)
        if self.fail:
            raise RuntimeError("simulated LLM outage")

        class Reply:
            content = self.reply

        return Reply()


@pytest.mark.parametrize(
    "question,expected_intent,expected_machine",
    [
        ("What are the details of machine PRESS-01?", "machine_details", "PRESS-01"),
        ("List the incident history for CNC-02.", "incident_history", "CNC-02"),
        ("Show maintenance history for PUMP-03.", "maintenance_history", "PUMP-03"),
        ("Give me a factory-wide incident summary.", "incident_summary", None),
        ("How many incidents does COMP-04 have?", "machine_incident_count", "COMP-04"),
        ("What is the current status of CONV-05?", "machine_status", "CONV-05"),
        ("Search for bearing replacement.", "search_factory_records", None),
    ],
)
def test_rule_based_intent_classification(question, expected_intent, expected_machine):
    intent, machine_id = classify_intent(question)
    assert intent == expected_intent
    assert machine_id == expected_machine


def test_extract_machine_id_ignores_record_ids_and_extracts_unknown_ids():
    assert extract_machine_id("Tell me about press 01") == "PRESS-01"
    assert extract_machine_id("What happened to MNT-003 and INC-005?") is None
    assert extract_machine_id("Tell me everything about ZZZ-99.") == "ZZZ-99"


def test_select_tool_requires_machine_for_machine_tools():
    tool, args, error = select_tool("machine_details", None, "Tell me about the machine")
    assert tool is None and args == {} and "machine ID" in error
    tool, args, error = select_tool("machine_details", "PRESS-01", "Tell me about PRESS-01")
    assert error is None and tool == "get_machine_details" and args == {"machine_id": "PRESS-01"}


def test_workflow_runs_all_seven_steps_and_logs_every_step(agent):
    result = agent.run(
        "What are the details of machine PRESS-01? Include its machine type and record counts.",
        session_id="wf-details",
        task_id="wf-details-task",
    )
    assert result["status"] == "success"
    assert result["tool_name"] == "get_machine_details"
    assert result["tool_call_count"] == 1
    assert result["workflow_steps"] == EXPECTED_STEPS
    assert result["action_log_ids"] == list(range(1, 8))
    assert result["tool_result"]["found"] is True
    assert result["tool_result"]["counts"]["total"] == 17
    assert "PRESS-01" in result["answer"]
    assert "Hydraulic press" in result["answer"]
    assert "synthetic demonstration data" in result["answer"]
    assert len(agent.logger.get_logs_by_task("wf-details-task")) == 7


def test_workflow_uses_incident_and_maintenance_tools(agent):
    incidents = agent.run("List the incident history for CNC-02.", session_id="wf-incidents")
    assert incidents["tool_name"] == "get_incident_history"
    assert incidents["status"] == "success"
    assert incidents["tool_result"]["count"] == 2
    assert {record["record_id"] for record in incidents["tool_result"]["records"]} == {
        "INC-005", "INC-008"
    }
    assert "INC-005" in incidents["answer"] and "INC-008" in incidents["answer"]

    maintenance = agent.run("Show the maintenance history for PUMP-03.", session_id="wf-maint")
    assert maintenance["tool_name"] == "get_maintenance_history"
    assert maintenance["tool_result"]["count"] == 2
    assert {record["record_id"] for record in maintenance["tool_result"]["records"]} == {
        "MNT-005", "MNT-011"
    }
    assert "MNT-005" in maintenance["answer"] and "MNT-011" in maintenance["answer"]


def test_workflow_summary_is_grounded_in_sqlite(agent):
    result = agent.run(
        "Give me a factory-wide incident summary by machine, severity and status.",
        session_id="wf-summary",
    )
    assert result["tool_name"] == "get_incident_summary"
    assert result["tool_result"]["total"] == 12
    assert result["tool_result"]["by_machine"]["PRESS-01"] == 4
    assert result["tool_result"]["by_severity"]["High"] == 4
    assert result["tool_result"]["by_status"]["Closed"] == 11
    assert "12" in result["answer"]


def test_missing_machine_answer_is_honest_and_does_not_invent(agent):
    result = agent.run(
        "Tell me everything about machine ZZZ-99.",
        session_id="wf-missing",
        task_id="wf-missing-task",
    )
    assert result["status"] == "success"
    assert result["tool_name"] == "get_machine_details"
    assert result["tool_result"]["ok"] is True
    assert result["tool_result"]["found"] is False
    assert result["tool_result"]["records"] == []
    assert "cannot find" in result["answer"].lower()
    assert "ZZZ-99" in result["answer"]
    assert "hydraulic press" not in result["answer"].lower()
    assert result["tool_call_count"] == 1


def test_empty_question_is_logged_as_error_without_tool_call(agent):
    result = agent.run("   ", session_id="wf-empty", task_id="wf-empty-task")
    assert result["status"] == "error"
    assert result["answer"] == NO_DATA_MESSAGE
    assert result["tool_name"] is None
    assert result["tool_call_count"] == 0
    logs = agent.logger.get_logs_by_task("wf-empty-task")
    assert all(log["status"] == "error" for log in logs)
    assert {log["agent_step"] for log in logs} == {
        "received_question",
        "intent_understood",
        "tool_selected",
        "result_processed",
        "answer_generated",
        "workflow_complete",
    }


def test_unknown_topic_falls_back_to_search_and_refuses_honestly(agent):
    result = agent.run(
        "What is the secret production target for next quarter?",
        session_id="wf-search",
    )
    assert result["tool_name"] == "search_factory_records"
    assert result["tool_call_count"] == 1
    assert result["tool_result"]["ok"] is True
    assert result["tool_result"]["found"] is False
    assert "cannot find" in result["answer"].lower()


def test_tool_exception_is_logged_as_error_and_answered_honestly(tmp_path):
    def failing_tool(machine_id: str) -> dict:
        raise RuntimeError("simulated tool crash")

    failing_structured = StructuredTool.from_function(
        func=failing_tool,
        name="get_machine_details",
        description="Test-only failing tool used to verify error logging.",
        args_schema=MachineIdArgs,
    )
    broken_agent = FactoryPulseAgent(
        log_db_path=str(tmp_path / "broken.sqlite"),
        use_llm=False,
        tool_overrides={"get_machine_details": failing_structured},
    )
    result = broken_agent.run(
        "What are the details of machine PRESS-01?",
        session_id="wf-tool-error",
        task_id="wf-tool-error-task",
    )
    assert result["status"] == "error"
    assert result["tool_result"]["ok"] is False
    assert "simulated tool crash" in result["tool_result"]["error"]
    assert "cannot retrieve" in result["answer"].lower()
    tool_logs = [
        log for log in broken_agent.logger.get_logs_by_task("wf-tool-error-task")
        if log["agent_step"] == "tool_execution"
    ]
    assert len(tool_logs) == 1
    assert tool_logs[0]["status"] == "error"
    assert "simulated tool crash" in tool_logs[0]["error_message"]
    assert "simulated tool crash" in tool_logs[0]["tool_output"]


def test_fake_llm_receives_only_grounded_tool_json(tmp_path):
    fake = FakeLLM("The database reports PRESS-01 is a Hydraulic press with 17 records.")
    llm_agent = FactoryPulseAgent(
        log_db_path=str(tmp_path / "llm.sqlite"), use_llm=True, llm=fake
    )
    result = llm_agent.run(
        "What are the details of machine PRESS-01?",
        session_id="wf-llm",
        task_id="wf-llm-task",
    )
    assert result["llm_used"] is True
    assert result["answer"] == fake.reply
    assert len(fake.calls) == 1
    system_message = fake.calls[0][0][1]
    human_message = fake.calls[0][1][1]
    assert "TOOL RESULT JSON" in human_message
    assert '"machine_id": "PRESS-01"' in human_message
    assert '"total": 17' in human_message
    assert "Never invent" in system_message or "never invent" in system_message.lower()
    assert "synthetic demonstration data" in system_message
    assert "gsk_" not in human_message


def test_llm_failure_falls_back_to_grounded_deterministic_answer(tmp_path):
    fake = FakeLLM(fail=True)
    llm_agent = FactoryPulseAgent(
        log_db_path=str(tmp_path / "llm-fail.sqlite"), use_llm=True, llm=fake
    )
    result = llm_agent.run(
        "What are the details of machine PRESS-01?",
        session_id="wf-llm-fail",
        task_id="wf-llm-fail-task",
    )
    assert result["status"] == "success"
    assert result["llm_used"] is False
    assert "simulated LLM outage" in result["llm_error"]
    assert "PRESS-01" in result["answer"]
    logs = llm_agent.logger.get_logs_by_task("wf-llm-fail-task")
    assert any(
        log["agent_step"] == "llm_generation_error" and log["status"] == "error"
        for log in logs
    )
    assert llm_agent.logger.count_tool_calls(task_id="wf-llm-fail-task") == 1


def test_agent_http_endpoint_returns_answer_and_log_ids(live_server, monkeypatch):
    captured = {}

    def fake_run_agent(message, *, session_id=None, task_id=None):
        captured.update(message=message, session_id=session_id, task_id=task_id)
        return {
            "answer": "CNC-02 has 2 incident records: INC-005 and INC-008.",
            "session_id": session_id,
            "task_id": task_id,
            "intent": "incident_history",
            "tool_name": "get_incident_history",
            "tool_input": {"machine_id": "CNC-02", "limit": 50},
            "status": "success",
            "llm_used": False,
            "tool_call_count": 1,
            "action_log_ids": [1, 2, 3, 4, 5, 6, 7],
        }

    monkeypatch.setattr(server, "run_agent", fake_run_agent)
    body = json.dumps(
        {"message": "List the incident history for CNC-02.", "session_id": "api-s", "task_id": "T02"}
    )
    status, _, payload = request(
        live_server, "POST", "/agent", body=body, headers={"Content-Type": "application/json"}
    )
    assert status == 200
    data = json.loads(payload)
    assert data["answer"].startswith("CNC-02 has 2 incident records")
    assert data["session_id"] == "api-s"
    assert data["task_id"] == "T02"
    assert data["tool_name"] == "get_incident_history"
    assert data["status"] == "success"
    assert data["tool_call_count"] == 1
    assert data["action_log_ids"] == [1, 2, 3, 4, 5, 6, 7]
    assert captured == {
        "message": "List the incident history for CNC-02.",
        "session_id": "api-s",
        "task_id": "T02",
    }


def test_agent_http_endpoint_validates_and_handles_failure(live_server, monkeypatch):
    status, _, _ = request(
        live_server, "POST", "/agent", body="{}", headers={"Content-Type": "text/plain"}
    )
    assert status == 415

    status, _, _ = request(
        live_server, "POST", "/agent", body="{bad", headers={"Content-Type": "application/json"}
    )
    assert status == 400

    status, _, _ = request(
        live_server, "POST", "/agent", body="", headers={"Content-Type": "application/json"}
    )
    assert status == 413

    status, _, _ = request(
        live_server, "POST", "/unknown", body="{}", headers={"Content-Type": "application/json"}
    )
    assert status == 404

    for payload in [
        {},
        {"message": ""},
        {"message": "   "},
        {"message": "x" * 1001},
        {"message": "hello", "session_id": ""},
        {"message": "hello", "task_id": "t" * 129},
        {"message": 123},
        ["hello"],
    ]:
        body = json.dumps(payload)
        status, _, response = request(
            live_server, "POST", "/agent", body=body, headers={"Content-Type": "application/json"}
        )
        assert status == 400, f"Expected 400 for {payload!r}"
        assert "error" in json.loads(response)

    def failing_agent(message, *, session_id=None, task_id=None):
        raise RuntimeError("simulated agent failure")

    monkeypatch.setattr(server, "run_agent", failing_agent)
    body = json.dumps({"message": "List incidents for CNC-02."})
    status, _, payload = request(
        live_server, "POST", "/agent", body=body, headers={"Content-Type": "application/json"}
    )
    assert status == 503
    assert json.loads(payload) == {"error": "Agent unavailable. Please try again shortly."}


def test_agent_logs_http_endpoint_reads_persistent_logs(live_server, monkeypatch, tmp_path):
    log_db = tmp_path / "api-logs.sqlite"
    monkeypatch.setenv("FACTORYPULSE_AGENT_LOG_DB", str(log_db))
    logger = ActionLogger()
    logger.log_action(
        session_id="log-session",
        task_id="log-task",
        agent_step="tool_execution",
        tool_name="get_machine_status",
        tool_input={"machine_id": "PUMP-03"},
        tool_output={"status": "warning"},
    )
    status, _, payload = request(
        live_server, "GET", "/agent/logs?session_id=log-session&limit=10"
    )
    assert status == 200
    data = json.loads(payload)
    assert data["count"] == 1
    assert data["logs"][0]["agent_step"] == "tool_execution"
    assert data["logs"][0]["tool_name"] == "get_machine_status"
    assert data["logs"][0]["tool_input"] == {"machine_id": "PUMP-03"}
    assert data["logs"][0]["tool_output"] == {"status": "warning"}

    status, _, payload = request(live_server, "GET", "/agent/logs?task_id=log-task")
    assert status == 200 and json.loads(payload)["count"] == 1

    status, _, _ = request(live_server, "GET", "/agent/logs?limit=0")
    assert status == 400
