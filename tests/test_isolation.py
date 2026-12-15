"""Per-session document and conversation isolation (offline; embeddings stubbed)."""
import asyncio
import sqlite3

import numpy as np
from fastapi.testclient import TestClient

from apps.api import main
from tests.test_storage import pdf

A = {"X-ARWA-Session": "a" * 32}
B = {"X-ARWA-Session": "b" * 32}


def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(main, "STORE_DIR", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    monkeypatch.setattr(main, "embed_chunks", lambda *a, **kw: np.array([[1, 0]], dtype="float32"))


def test_sessions_cannot_see_or_touch_each_others_documents(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    with TestClient(main.app) as client:
        doc = client.post("/api/v1/documents/upload", headers=A,
                          files={"file": ("a.pdf", pdf())}).json()["document_id"]
        asyncio.run(main.db.save_message("m1", doc, [doc], "assistant", "secret excerpt", owner="s:" + "a" * 32))

        assert [d["document_id"] for d in client.get("/api/v1/documents", headers=A).json()] == [doc]
        assert client.get("/api/v1/documents", headers=B).json() == []
        assert client.get("/api/v1/documents").json() == []  # header-less default namespace
        assert client.get(f"/api/v1/documents/{doc}", headers=B).status_code == 404
        assert client.delete(f"/api/v1/documents/{doc}", headers=B).status_code == 404
        chat = client.post("/api/v1/chat", headers=B, json={"query": "q", "document_ids": [doc]})
        assert chat.status_code == 404
        assert client.get(f"/api/v1/chat/{doc}", headers=B).json()["messages"] == []
        assert len(client.get(f"/api/v1/chat/{doc}", headers=A).json()["messages"]) == 1

        # Owner deletion removes the index files and the stored excerpts.
        assert client.delete(f"/api/v1/documents/{doc}", headers=A).status_code == 200
        assert client.get(f"/api/v1/chat/{doc}", headers=A).json()["messages"] == []
        assert not (tmp_path / f"{doc}.faiss").exists()


def test_invalid_session_header_rejected(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    with TestClient(main.app) as client:
        assert client.get("/api/v1/documents", headers={"X-ARWA-Session": "../x"}).status_code == 400


def test_legacy_database_is_migrated_to_default_owner(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    con = sqlite3.connect(tmp_path / "test.db")
    con.execute("CREATE TABLE documents (id TEXT PRIMARY KEY, filename TEXT NOT NULL, page_count INTEGER "
                "NOT NULL, chunk_count INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'indexed', "
                "uploaded_at TEXT NOT NULL)")
    con.execute("INSERT INTO documents VALUES ('old', 'old.pdf', 1, 1, 'indexed', '2024-01-01')")
    con.commit()
    con.close()
    with TestClient(main.app) as client:
        assert [d["document_id"] for d in client.get("/api/v1/documents").json()] == ["old"]
        assert client.get("/api/v1/documents", headers=A).json() == []
