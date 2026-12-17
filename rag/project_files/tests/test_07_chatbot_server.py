"""Existing chatbot and HTTP API still work; answers stay grounded in metadata context."""
import http.client
import json
import os
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from langchain_core.documents import Document

import chatbot
import server

PROJECT_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture()
def live_server(monkeypatch):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.ChatHandler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield port, monkeypatch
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


def test_chatbot_public_interface_is_preserved():
    assert Path(chatbot.BASE_DIR) == PROJECT_DIR
    assert chatbot.EMBEDDING_MODEL == "sentence-transformers/all-MiniLM-L6-v2"
    assert chatbot.LLM_MODEL == "openai/gpt-oss-20b"
    assert callable(chatbot.answer_question)
    assert callable(chatbot.load_chain)
    assert "cannot find sufficient information" in chatbot.NO_INFO_MESSAGE.lower()
    assert "Answer using only the reference context" in chatbot.SYSTEM_PROMPT
    assert "I cannot find sufficient information" in chatbot.SYSTEM_PROMPT
    assert callable(server.ChatHandler)


def test_format_context_includes_retrieved_metadata():
    chunks = chatbot.retrieve_chunks(
        "What was the abnormal vibration reading on PRESS-01 on 29 September 2026?", k=1
    )
    context = chatbot.format_context(chunks)
    top = chunks[0]
    assert "[Chunk 1 |" in context
    assert f"chunk_id: {top['chunk_id']}" in context
    assert f"doc_id: {top['doc_id']}" in context
    assert f"source: {top['source']}" in context
    assert f"date: {top['date']}" in context
    assert f"category: {top['category']}" in context
    assert f"machine_id: {top['machine_id']}" in context
    assert "data_origin: synthetic_demo" in context
    assert top["content"] in context


def test_answer_question_sends_grounded_labelled_context_and_returns_llm_reply(monkeypatch):
    captured = {}

    class FakeRetriever:
        def invoke(self, question):
            captured["retrieved_for"] = question
            return [
                Document(
                    page_content="Synthetic sensor reading SR-001 ... Value: 8.6 mm/s. Status: alarm.",
                    metadata={
                        "doc_id": "SR-001",
                        "chunk_id": "SR-001-C01",
                        "source": "sensor_readings.csv",
                        "date": "2026-09-29",
                        "category": "vibration_reading",
                        "machine_id": "PRESS-01",
                        "data_origin": "synthetic_demo",
                    },
                )
            ]

    class FakeLLM:
        def invoke(self, messages):
            captured["messages"] = messages

            class Reply:
                content = "The recorded vibration was 8.6 mm/s (sensor_readings.csv, synthetic demonstration data)."

            return Reply()

    monkeypatch.setattr(chatbot, "load_chain", lambda: (FakeRetriever(), FakeLLM()))
    answer = chatbot.answer_question("What was the PRESS-01 vibration reading on 29 September 2026?")
    assert answer.startswith("The recorded vibration was 8.6 mm/s")
    assert captured["retrieved_for"] == "What was the PRESS-01 vibration reading on 29 September 2026?"
    system_message = captured["messages"][0][1]
    human_message = captured["messages"][1][1]
    assert captured["messages"][0][0] == "system" and captured["messages"][1][0] == "human"
    assert human_message == "What was the PRESS-01 vibration reading on 29 September 2026?"
    assert "Answer using only the reference context" in system_message
    assert "does not contain enough information" in system_message
    assert "[Chunk 1 | chunk_id: SR-001-C01" in system_message
    assert "source: sensor_readings.csv" in system_message
    assert "machine_id: PRESS-01" in system_message
    assert "data_origin: synthetic_demo" in system_message
    assert "Value: 8.6 mm/s" in system_message
    assert "Reference context:" in system_message


def test_answer_question_states_insufficient_information_without_context(monkeypatch):
    class EmptyRetriever:
        def invoke(self, question):
            return []

    class NeverCalledLLM:
        def invoke(self, messages):
            raise AssertionError("LLM must not be called when no context is retrieved")

    monkeypatch.setattr(chatbot, "load_chain", lambda: (EmptyRetriever(), NeverCalledLLM()))
    answer = chatbot.answer_question("What is the secret production target for next quarter?")
    assert answer == chatbot.NO_INFO_MESSAGE
    assert "cannot find sufficient information" in answer.lower()
    assert chatbot.answer_question("   ") == chatbot.NO_INFO_MESSAGE


def test_live_server_health_homepage_and_existing_routes(live_server):
    port, monkeypatch = live_server

    status, headers, payload = request(port, "GET", "/health")
    assert status == 200
    assert json.loads(payload) == {"status": "ok"}
    assert headers.get("Content-Type", "").startswith("application/json")

    status, headers, payload = request(port, "GET", "/")
    html = payload.decode("utf-8")
    assert status == 200
    assert headers.get("Content-Type", "").startswith("text/html")
    assert "FactoryPulse Assistant" in html
    assert 'const CHAT_ENDPOINT = "/chat";' in html
    assert 'fetch(CHAT_ENDPOINT' in html

    status, _, payload = request(port, "GET", "/does-not-exist")
    assert status == 404
    assert json.loads(payload) == {"error": "Not found"}

    monkeypatch.setattr(server, "answer_question", lambda message: f"echo: {message}")
    body = json.dumps({"message": "How does maintenance work?"})
    status, _, payload = request(
        port, "POST", "/chat", body=body, headers={"Content-Type": "application/json"}
    )
    assert status == 200
    assert json.loads(payload) == {"answer": "echo: How does maintenance work?"}


def test_chat_endpoint_rejects_invalid_requests_and_handles_failures(live_server):
    port, monkeypatch = live_server

    status, _, _ = request(port, "POST", "/chat", body="{}", headers={"Content-Type": "text/plain"})
    assert status == 415

    status, _, _ = request(port, "POST", "/chat", body="{not json", headers={"Content-Type": "application/json"})
    assert status == 400

    status, _, _ = request(port, "POST", "/unknown", body="{}", headers={"Content-Type": "application/json"})
    assert status == 404

    for payload in [
        {"message": ""},
        {"message": "   "},
        {"message": "x" * 1001},
        {"not_message": "hello"},
        ["hello"],
    ]:
        body = json.dumps(payload)
        status, _, response = request(
            port, "POST", "/chat", body=body, headers={"Content-Type": "application/json"}
        )
        assert status == 400, f"Expected 400 for payload {payload!r}"
        assert "error" in json.loads(response)

    def failing_answer(message):
        raise RuntimeError("simulated LLM failure")

    monkeypatch.setattr(server, "answer_question", failing_answer)
    body = json.dumps({"message": "Will this fail?"})
    status, _, payload = request(
        port, "POST", "/chat", body=body, headers={"Content-Type": "application/json"}
    )
    assert status == 503
    assert json.loads(payload) == {"error": "Chatbot unavailable. Please try again shortly."}


@pytest.mark.skipif(
    not os.getenv("GROQ_API_KEY"),
    reason="GROQ_API_KEY is not configured; live Groq generation is not exercised (no key is bundled).",
)
def test_live_groq_answer_when_key_is_configured():
    answer = chatbot.answer_question(
        "What abnormal vibration reading was recorded on PRESS-01 on 29 September 2026 and what caused it?"
    )
    assert isinstance(answer, str) and answer.strip()
