from io import BytesIO
import numpy as np
from fastapi.testclient import TestClient
from PyPDF2 import PdfWriter
from PyPDF2.generic import DictionaryObject, NameObject, DecodedStreamObject

from apps.api import main
from rag import retriever
from evaluate import score


def pdf():
    writer = PdfWriter()
    writer.add_blank_page(300, 300)
    page = writer.pages[0]
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 20 100 Td (Orchids grow here) Tj ET")
    page[NameObject("/Contents")] = stream
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def test_pdf_restart_and_scope(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(main, "STORE_DIR", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    vector = np.array([[1, 0]], dtype="float32")
    monkeypatch.setattr(main, "embed_chunks", lambda *a, **kw: vector)
    monkeypatch.setattr(retriever, "embed_query", lambda *a, **kw: vector)
    with TestClient(main.app) as client:
        ids = []
        for name in ("a.pdf", "b.pdf"):
            result = client.post("/api/v1/documents/upload", files={"file": (name, pdf())})
            assert result.status_code == 200, result.text
            ids.append(result.json()["document_id"])
    with TestClient(main.app) as client:
        assert len(client.get("/api/v1/documents").json()) == 2
        hits = retriever.retrieve("flowers", [ids[1]], str(tmp_path))
        assert [hit.document_id for hit in hits] == ids[1:]
        assert "Orchids" in hits[0].text


def test_metrics():
    row = dict(relevant=["a", "b"], retrieved=["a", "c"], citation_supported=[True, False],
               claim_supported=[True], latency_ms=11, cost_usd=None)
    result = score([row], 2)
    assert result["recall@2"] == result["citation_precision"] == .5
    assert result["faithfulness"] == 1
    assert result["total_usd"] is None


def test_verifier_failure_never_streams_answer(tmp_path, monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    monkeypatch.setattr(main, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(main, "STORE_DIR", str(tmp_path))
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(key, "fixture")

    async def documents(owner=None):
        return [{"document_id": "fixture"}]

    async def tokens():
        yield "unchecked answer"

    @asynccontextmanager
    async def stream(**kwargs):
        yield SimpleNamespace(text_stream=tokens())

    verified = []

    def fail(state):
        verified.append(state["answer"])
        raise RuntimeError("private error")

    monkeypatch.setattr(main.db, "get_all_documents", documents)
    monkeypatch.setattr(main, "AsyncAnthropic", lambda **kw: SimpleNamespace(
        messages=SimpleNamespace(stream=stream)))
    for stage in ("run_planner", "run_retriever", "run_tool_executor"):
        monkeypatch.setattr(main, stage, lambda state: {})
    monkeypatch.setattr(main, "run_verifier", fail)
    with TestClient(main.app) as client:
        response = client.post("/api/v1/chat", json={"query": "test", "document_ids": ["fixture"]})
        assert verified == ["unchecked answer"]
        assert "unchecked answer" not in response.text
        assert "private error" not in response.text
        assert "Chat processing failed" in response.text
