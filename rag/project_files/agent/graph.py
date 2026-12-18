"""LangGraph workflow for the FactoryPulse V0.5 factory-data agent.

Workflow (one linear LangGraph state machine):

    receive_question -> understand_intent -> select_tool -> execute_tool
        -> process_result -> generate_answer -> finalize_workflow

Every node writes an ``agent_action_logs`` row.  The ``execute_tool`` node
also writes one row with ``agent_step = "tool_execution"`` for each actual
LangChain tool invocation (success or error), which makes the tool-call count
easy to verify.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from functools import lru_cache
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

import chatbot
from agent.logger import ActionLogger
from agent.prompts import (
    NO_DATA_MESSAGE,
    SYNTHETIC_NOTICE,
    build_answer,
    build_answer_messages,
)
from agent.tools import TOOL_MAP, TOOLS

BASE_DIR = chatbot.BASE_DIR

STEP_RECEIVED = "received_question"
STEP_INTENT = "intent_understood"
STEP_SELECTED = "tool_selected"
STEP_TOOL = "tool_execution"
STEP_PROCESSED = "result_processed"
STEP_ANSWER = "answer_generated"
STEP_LLM_ERROR = "llm_generation_error"
STEP_COMPLETE = "workflow_complete"
STEP_FAILED = "workflow_failed"

INTENT_DETAILS = "machine_details"
INTENT_STATUS = "machine_status"
INTENT_INCIDENTS = "incident_history"
INTENT_MAINTENANCE = "maintenance_history"
INTENT_SUMMARY = "incident_summary"
INTENT_COUNT = "machine_incident_count"
INTENT_SEARCH = "search_factory_records"
INTENT_INVALID = "invalid"

MACHINE_ID_CANDIDATE_RE = re.compile(
    r"\b([A-Za-z]{2,8})[\s_-]+(\d{2,4})\b"
)
IGNORED_ID_PREFIXES = {"MNT", "INC", "SR", "PDF", "GPT", "OSS", "LLM", "API", "HTTP", "V04", "V05"}


class AgentState(TypedDict, total=False):
    question: str
    session_id: str
    task_id: str | None
    intent: str
    machine_id: str | None
    tool_name: str | None
    tool_input: dict
    tool_result: dict | None
    answer: str
    status: str
    error: str | None
    llm_used: bool
    llm_error: str | None


def extract_machine_id(question: str) -> str | None:
    """Extract a fleet-style machine ID without confusing record IDs."""
    for prefix, number in MACHINE_ID_CANDIDATE_RE.findall(question or ""):
        prefix = prefix.upper()
        if prefix in IGNORED_ID_PREFIXES:
            continue
        return f"{prefix}-{number}"
    return None


def classify_intent(question: str) -> tuple[str, str | None]:
    """Rule-based intent classification used by the offline agent.

    This is deterministic, needs no API key, and never invents data.  The
    optional Groq model is used for answer wording, not for deciding which
    read-only tool to call.
    """
    text = (question or "").strip().lower()
    machine_id = extract_machine_id(question or "")
    if not text:
        return INTENT_INVALID, None

    def has(*phrases: str) -> bool:
        return any(phrase in text for phrase in phrases)

    if has(
        "factory-wide", "factory wide", "factory summary", "factory overview",
        "across the factory", "all machines", "incident summary", "overall summary",
        "summary of incidents", "summary of all incidents",
    ):
        return INTENT_SUMMARY, None

    if has(
        "maintenance history", "maintenance record", "maintenance records",
        "maintenance log", "maintenance logs", "show maintenance", "list maintenance",
        "service history", "work order", "work orders", "repair history",
        "maintenance was done", "maintenance done",
    ):
        return INTENT_MAINTENANCE, machine_id

    if has(
        "incident history", "incident log", "incident logs", "list incidents",
        "show incidents", "what happened", "failures", "breakdowns", "incident records",
    ):
        return INTENT_INCIDENTS, machine_id

    if has(
        "tell me about", "details", "information about", "profile",
        "specification", "specs", "everything about", "overview of",
    ):
        return INTENT_DETAILS, machine_id

    if has(
        "how many incident", "incident count", "count of incidents",
        "number of incidents", "count incidents",
    ):
        return INTENT_COUNT, machine_id

    if has("maintenance", "serviced", "repair"):
        return INTENT_MAINTENANCE, machine_id
    if has("incident", "problem", "fault"):
        return INTENT_INCIDENTS, machine_id
    if has("status", "current condition", "latest reading", "right now", "health", "condition"):
        return INTENT_STATUS, machine_id
    return INTENT_SEARCH, machine_id


def select_tool(
    intent: str, machine_id: str | None, question: str
) -> tuple[str | None, dict, str | None]:
    """Map an intent to a registered LangChain tool and validated arguments."""
    if intent == INTENT_INVALID:
        return None, {}, "A non-empty factory question is required."
    if intent in (INTENT_DETAILS, INTENT_STATUS):
        if not machine_id:
            return None, {}, (
                "A machine ID is required for this question (for example PRESS-01)."
            )
        tool_name = (
            "get_machine_details" if intent == INTENT_DETAILS else "get_machine_status"
        )
        return tool_name, {"machine_id": machine_id}, None
    if intent == INTENT_INCIDENTS:
        return "get_incident_history", {"machine_id": machine_id, "limit": 50}, None
    if intent == INTENT_MAINTENANCE:
        return "get_maintenance_history", {"machine_id": machine_id, "limit": 50}, None
    if intent == INTENT_SUMMARY:
        return "get_incident_summary", {}, None
    if intent == INTENT_COUNT:
        return "get_machine_incident_count", {"machine_id": machine_id}, None
    return "search_factory_records", {"query": question, "limit": 10}, None


def _load_llm():
    """Load the existing Groq model only when a key is configured."""
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env")
    if not os.getenv("GROQ_API_KEY"):
        return None
    from langchain_groq import ChatGroq

    return ChatGroq(model=chatbot.LLM_MODEL, temperature=0.0)


def _response_text(response: Any) -> str:
    content = getattr(response, "content", response)
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("content") or item))
            else:
                parts.append(str(item))
        content = " ".join(parts)
    return str(content or "").strip()


class FactoryPulseAgent:
    """Compiled LangGraph agent with persistent per-step action logging."""

    def __init__(
        self,
        *,
        log_db_path: str | None = None,
        use_llm: bool = True,
        llm: Any = None,
        tool_overrides: dict[str, Any] | None = None,
    ) -> None:
        self.logger = ActionLogger(log_db_path)
        self.tool_map = dict(TOOL_MAP)
        if tool_overrides:
            self.tool_map.update(tool_overrides)
        self.llm = llm if llm is not None else (_load_llm() if use_llm else None)
        self.graph = self._build_graph()

    # ------------------------------------------------------------------
    # Logging helper
    # ------------------------------------------------------------------
    def _log(
        self,
        state: AgentState,
        step: str,
        *,
        tool_name: str | None = None,
        tool_input: Any = None,
        tool_output: Any = None,
        status: str = "success",
        error_message: str | None = None,
    ) -> int:
        return self.logger.log_action(
            session_id=state.get("session_id") or "unknown-session",
            task_id=state.get("task_id"),
            agent_step=step,
            tool_name=tool_name,
            tool_input=tool_input,
            tool_output=tool_output,
            status=status,
            error_message=error_message,
        )

    # ------------------------------------------------------------------
    # Graph nodes
    # ------------------------------------------------------------------
    def _receive_question(self, state: AgentState) -> dict:
        raw_question = state.get("question") or ""
        question = raw_question.strip()
        if not question:
            self._log(
                state,
                STEP_RECEIVED,
                tool_input={"question": raw_question},
                status="error",
                error_message="Question is empty.",
            )
            return {"question": "", "status": "error", "error": "Question is empty."}
        self._log(
            state,
            STEP_RECEIVED,
            tool_input={"question": question},
            tool_output={"characters": len(question)},
        )
        return {"question": question, "status": "success", "error": None}

    def _understand_intent(self, state: AgentState) -> dict:
        question = state.get("question") or ""
        intent, machine_id = classify_intent(question)
        if intent == INTENT_INVALID:
            self._log(
                state,
                STEP_INTENT,
                tool_input={"question": question},
                status="error",
                error_message="Question is empty.",
            )
            return {"intent": intent, "machine_id": None}
        self._log(
            state,
            STEP_INTENT,
            tool_input={"question": question},
            tool_output={"intent": intent, "machine_id": machine_id},
        )
        return {"intent": intent, "machine_id": machine_id}

    def _select_tool(self, state: AgentState) -> dict:
        intent = state.get("intent") or INTENT_INVALID
        question = state.get("question") or ""
        machine_id = state.get("machine_id")
        tool_name, tool_input, selection_error = select_tool(intent, machine_id, question)
        if selection_error:
            self._log(
                state,
                STEP_SELECTED,
                tool_name=tool_name,
                tool_input=tool_input,
                tool_output={"intent": intent},
                status="error",
                error_message=selection_error,
            )
            return {
                "tool_name": None,
                "tool_input": tool_input,
                "status": "error",
                "error": selection_error,
            }
        self._log(
            state,
            STEP_SELECTED,
            tool_name=tool_name,
            tool_input=tool_input,
            tool_output={"intent": intent},
        )
        return {
            "tool_name": tool_name,
            "tool_input": tool_input,
            "status": "success",
            "error": None,
        }

    def _execute_tool(self, state: AgentState) -> dict:
        tool_name = state.get("tool_name")
        tool_input = state.get("tool_input") or {}
        if not tool_name:
            return {
                "tool_result": None,
                "status": "error",
                "error": state.get("error") or "No tool was selected.",
            }

        tool = self.tool_map.get(tool_name)
        if tool is None:
            message = f"Tool '{tool_name}' is not registered."
            self._log(
                state,
                STEP_TOOL,
                tool_name=tool_name,
                tool_input=tool_input,
                status="error",
                error_message=message,
            )
            return {"tool_result": {"ok": False, "found": False, "error": message}, "status": "error", "error": message}

        try:
            result = tool.invoke(tool_input)
        except Exception as exc:  # tool validation/runtime failure
            result = {
                "ok": False,
                "found": False,
                "tool": tool_name,
                "error": f"{type(exc).__name__}: {exc}",
            }
            self._log(
                state,
                STEP_TOOL,
                tool_name=tool_name,
                tool_input=tool_input,
                tool_output=result,
                status="error",
                error_message=result["error"],
            )
            return {"tool_result": result, "status": "error", "error": result["error"]}

        if not isinstance(result, dict):
            result = {"ok": False, "found": False, "tool": tool_name, "error": "Tool returned a non-dictionary result."}
        ok = result.get("ok", True) is not False
        error = None
        if not ok:
            error = str(result.get("error") or result.get("message") or "Tool reported an error.")
        self._log(
            state,
            STEP_TOOL,
            tool_name=tool_name,
            tool_input=tool_input,
            tool_output=result,
            status="success" if ok else "error",
            error_message=error,
        )
        return {
            "tool_result": result,
            "status": "success" if ok else "error",
            "error": error,
        }

    def _process_result(self, state: AgentState) -> dict:
        result = state.get("tool_result")
        if not isinstance(result, dict):
            message = state.get("error") or "No tool result to process."
            self._log(
                state,
                STEP_PROCESSED,
                status="error",
                error_message=message,
            )
            return {"status": "error", "error": message}

        counts = result.get("counts") if isinstance(result.get("counts"), dict) else {}
        records = result.get("records") if isinstance(result.get("records"), list) else []
        summary = {
            "ok": result.get("ok"),
            "found": result.get("found"),
            "count": result.get("count", counts.get("total")),
            "record_ids": [
                record.get("record_id")
                for record in records[:10]
                if isinstance(record, dict) and record.get("record_id")
            ],
        }
        status = "success" if result.get("ok") is not False else "error"
        self._log(
            state,
            STEP_PROCESSED,
            tool_name=state.get("tool_name"),
            tool_input=state.get("tool_input"),
            tool_output=summary,
            status=status,
            error_message=None if status == "success" else str(result.get("error") or ""),
        )
        return {}

    def _generate_answer(self, state: AgentState) -> dict:
        question = state.get("question") or ""
        tool_name = state.get("tool_name")
        result = state.get("tool_result")

        if not question:
            answer = NO_DATA_MESSAGE
            self._log(
                state,
                STEP_ANSWER,
                tool_output={"answer": answer, "llm_used": False},
                status="error",
                error_message="Cannot answer an empty question.",
            )
            return {"answer": answer, "llm_used": False}

        if not isinstance(result, dict):
            error = state.get("error") or ""
            if "machine id" in error.lower():
                answer = (
                    "I need a fleet machine ID (for example PRESS-01) to answer that question. "
                    "I will not guess which machine you mean. " + SYNTHETIC_NOTICE
                )
            else:
                answer = NO_DATA_MESSAGE
            self._log(
                state,
                STEP_ANSWER,
                tool_name=tool_name,
                tool_output={"answer": answer, "llm_used": False},
                status="success" if answer else "error",
            )
            return {"answer": answer, "llm_used": False}

        answer = ""
        llm_used = False
        llm_error = None
        if self.llm is not None and result.get("ok") is not False:
            try:
                response = self.llm.invoke(build_answer_messages(question, tool_name or "", result))
                text = _response_text(response)
                if text:
                    answer = text
                    llm_used = True
                else:
                    llm_error = "LLM returned empty content."
            except Exception as exc:
                llm_error = f"{type(exc).__name__}: {exc}"
            if llm_error:
                self._log(
                    state,
                    STEP_LLM_ERROR,
                    tool_name=tool_name,
                    status="error",
                    error_message=llm_error,
                )

        if not answer:
            answer = build_answer(tool_name, result)

        self._log(
            state,
            STEP_ANSWER,
            tool_name=tool_name,
            tool_output={"answer": answer, "llm_used": llm_used, "llm_error": llm_error},
            status="success" if answer else "error",
        )
        return {"answer": answer, "llm_used": llm_used, "llm_error": llm_error}

    def _finalize_workflow(self, state: AgentState) -> dict:
        session_id = state.get("session_id") or "unknown-session"
        task_id = state.get("task_id")
        if task_id:
            tool_calls = self.logger.count_tool_calls(
                session_id=session_id, task_id=task_id
            )
        else:
            tool_calls = self.logger.count_tool_calls(session_id=session_id)
        status = state.get("status") or "success"
        self._log(
            state,
            STEP_COMPLETE,
            tool_output={
                "status": status,
                "tool_call_count": tool_calls,
                "llm_used": bool(state.get("llm_used")),
            },
            status="success" if status != "error" else "error",
            error_message=state.get("error") if status == "error" else None,
        )
        return {}

    # ------------------------------------------------------------------
    # Graph construction / execution
    # ------------------------------------------------------------------
    def _build_graph(self):
        builder = StateGraph(AgentState)
        builder.add_node("receive_question", self._receive_question)
        builder.add_node("understand_intent", self._understand_intent)
        builder.add_node("select_tool", self._select_tool)
        builder.add_node("execute_tool", self._execute_tool)
        builder.add_node("process_result", self._process_result)
        builder.add_node("generate_answer", self._generate_answer)
        builder.add_node("finalize_workflow", self._finalize_workflow)

        builder.add_edge(START, "receive_question")
        builder.add_edge("receive_question", "understand_intent")
        builder.add_edge("understand_intent", "select_tool")
        builder.add_edge("select_tool", "execute_tool")
        builder.add_edge("execute_tool", "process_result")
        builder.add_edge("process_result", "generate_answer")
        builder.add_edge("generate_answer", "finalize_workflow")
        builder.add_edge("finalize_workflow", END)
        return builder.compile()

    def run(
        self,
        question: str,
        *,
        session_id: str | None = None,
        task_id: str | None = None,
    ) -> dict:
        """Run the workflow and return the answer plus action-log evidence."""
        question = (question or "").strip()
        session_id = session_id or f"sess-{uuid.uuid4().hex}"
        task_id = task_id or None
        initial: AgentState = {
            "question": question,
            "session_id": session_id,
            "task_id": task_id,
            "status": "success",
            "error": None,
            "llm_used": False,
        }
        try:
            final = self.graph.invoke(initial)
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            try:
                self.logger.log_action(
                    session_id=session_id,
                    task_id=task_id,
                    agent_step=STEP_FAILED,
                    status="error",
                    error_message=message,
                )
            except Exception:
                pass
            logs = self.logger.get_logs_by_session(session_id, limit=5000)
            return {
                "answer": NO_DATA_MESSAGE,
                "session_id": session_id,
                "task_id": task_id,
                "intent": None,
                "tool_name": None,
                "tool_input": None,
                "tool_result": None,
                "status": "error",
                "error": message,
                "llm_used": False,
                "action_log_ids": [log["id"] for log in logs],
                "tool_call_count": self.logger.count_tool_calls(session_id=session_id),
                "workflow_steps": [log["agent_step"] for log in logs],
            }

        logs = self.logger.get_logs_by_session(session_id, limit=5000)
        return {
            "answer": final.get("answer") or NO_DATA_MESSAGE,
            "session_id": session_id,
            "task_id": task_id,
            "intent": final.get("intent"),
            "machine_id": final.get("machine_id"),
            "tool_name": final.get("tool_name"),
            "tool_input": final.get("tool_input"),
            "tool_result": final.get("tool_result"),
            "status": final.get("status", "success"),
            "error": final.get("error"),
            "llm_used": bool(final.get("llm_used")),
            "llm_error": final.get("llm_error"),
            "action_log_ids": [log["id"] for log in logs],
            "tool_call_count": self.logger.count_tool_calls(session_id=session_id),
            "workflow_steps": [log["agent_step"] for log in logs],
        }


@lru_cache(maxsize=1)
def get_agent() -> FactoryPulseAgent:
    """Shared default agent for the HTTP server."""
    return FactoryPulseAgent()


def run_agent(
    question: str,
    *,
    session_id: str | None = None,
    task_id: str | None = None,
) -> dict:
    """Convenience entry point used by ``server.py``."""
    return get_agent().run(question, session_id=session_id, task_id=task_id)


__all__ = [
    "AgentState",
    "FactoryPulseAgent",
    "classify_intent",
    "extract_machine_id",
    "get_agent",
    "run_agent",
    "select_tool",
]
