"""SSE ordering and verifier-context regression tests (offline, all models stubbed)."""
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

from fastapi.testclient import TestClient

from apps.api import main
from agent.state import AgentTraceStep, Citation, RetrievedChunk


def _events(body: str) -> list[dict]:
    out = []
    for part in body.split("\n\n"):
        part = part.strip()
        if part.startswith("data:") and part[5:].strip() != "[DONE]":
            out.append(json.loads(part[5:].strip()))
    return out


def _stub_pipeline(monkeypatch, tmp_path, verifier):
    monkeypatch.setattr(main, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(main, "STORE_DIR", str(tmp_path))
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(key, "fixture")

    async def documents(owner=None):
        return [{"document_id": "doc", "filename": "doc.pdf"}]

    prompts = []

    async def tokens():
        yield "draft "
        yield "answer"

    @asynccontextmanager
    async def stream(**kwargs):
        prompts.append(kwargs["messages"][0]["content"])
        yield SimpleNamespace(text_stream=tokens())

    chunks = [RetrievedChunk(text=f"chunk {i}", document_id="doc", filename="doc.pdf", page=i + 1,
                             score=0.9 - i / 100) for i in range(10)]

    def retrieve(state):
        step = AgentTraceStep("RETRIEVE", "complete", "stub", 0, None)
        return {"retrieved_chunks": chunks, "retrieval_confidence": 0.9,
                "trace": list(state["trace"]) + [step]}

    monkeypatch.setattr(main.db, "get_all_documents", documents)
    monkeypatch.setattr(main, "AsyncAnthropic", lambda **kw: SimpleNamespace(
        messages=SimpleNamespace(stream=stream)))
    monkeypatch.setattr(main, "run_planner", lambda state: {})
    monkeypatch.setattr(main, "run_retriever", retrieve)
    monkeypatch.setattr(main, "run_tool_executor", lambda state: {})
    monkeypatch.setattr(main, "run_verifier", verifier)
    return prompts


def test_answer_text_only_after_verify_and_verifier_sees_prompt_context(tmp_path, monkeypatch):
    seen = {}

    def verify(state):
        seen["chunks"] = [c.text for c in state["retrieved_chunks"]]
        c = state["retrieved_chunks"][0]
        step = AgentTraceStep("VERIFY", "complete", "ok", 0, None)
        return {"citations": [Citation(1, c.document_id, c.filename, c.page, c.text, c.score)],
                "hallucination_risk": "low", "retrieval_confidence": 0.8,
                "trace": list(state["trace"]) + [step]}

    prompts = _stub_pipeline(monkeypatch, tmp_path, verify)
    with TestClient(main.app) as client:
        events = _events(client.post("/api/v1/chat", json={"query": "q", "document_ids": ["doc"]}).text)

    kinds = [e["type"] if e["type"] != "trace" else e["step"]["name"] for e in events]
    assert kinds.index("text") > kinds.index("VERIFY")
    assert kinds[-1] == "done" and events[-1]["answer"] == "draft answer"
    # Exactly the 8 chunks placed in the answer prompt reach the verifier.
    assert seen["chunks"] == [f"chunk {i}" for i in range(8)]
    assert "chunk 7" in prompts[0] and "chunk 8" not in prompts[0]


def test_fail_closed_verdict_still_flags_answer(tmp_path, monkeypatch):
    def verify(state):
        step = AgentTraceStep("VERIFY", "error", "Hallucination risk: HIGH", 0, None)
        return {"citations": [], "hallucination_risk": "high", "retrieval_confidence": 0.0,
                "trace": list(state["trace"]) + [step]}

    _stub_pipeline(monkeypatch, tmp_path, verify)
    with TestClient(main.app) as client:
        events = _events(client.post("/api/v1/chat", json={"query": "q", "document_ids": ["doc"]}).text)
    done = events[-1]
    assert done["type"] == "done"
    assert done["citations"] == [] and done["hallucination_risk"] == "high" and done["confidence"] == 0.0
