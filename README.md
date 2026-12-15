# ARWA — Document Research Assistant

An experimental retrieval-augmented research assistant for querying PDF collections with page-level citations, answers released after verification runs and visible execution traces.

## Features

- PDF ingestion (up to 50 MB per file), page-aware text chunking and OpenAI embeddings.
- Persistent per-document FAISS indexes and SQLite-backed document and conversation storage.
- Planning, retrieval, reasoning and verification stages with a bounded low-confidence retrieval retry in the LangGraph implementation.
- Claude-generated answers and source verification, with server-sent events (SSE) for stage updates and final answer delivery.
- Next.js interface for document management, citations and execution traces.

## Architecture

```mermaid
flowchart TD
    A[Next.js client] --> B[FastAPI]
    B --> C[PDF extraction and chunking]
    C --> D[OpenAI embeddings]
    D --> E[FAISS indexes]
    B --> F[Plan and retrieve]
    E --> F
    F --> G[Claude reasoning]
    G --> H[Source verification]
    H --> I[SSE answer and citations]
    I --> A
    B --> J[(SQLite metadata and conversations)]
```

The repository includes a LangGraph execution graph and a separate streaming API path. The tool-execution node is currently a stub, not a working external tool integration.

## Local development

Use Python 3.11 and a compatible Node.js version (20 recommended). Run the API and web application in separate terminals.

### API

```bash
cd apps/api
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Set `OPENAI_API_KEY` and `ANTHROPIC_API_KEY` in the local `.env` file. Never commit credentials. Then start:

```bash
uvicorn main:app --host 127.0.0.1 --port 8000
```

Health check: http://localhost:8000/api/v1/health. Interactive API documentation: http://localhost:8000/docs.

### Web

```bash
cd apps/web
npm install
npm run dev
```

Open http://localhost:3000. The default API URL is `http://localhost:8000/api/v1`; override it with `NEXT_PUBLIC_API_URL` if needed.

From the repository root run `docker compose up --build` with Compose 2.24+ and BuildKit. The optional apps/api/.env supplies provider credentials. SQLite, chunk text and FAISS persist under ./data. Use a disposable data directory for testing. Both ports bind to loopback. The browser API URL is fixed at build time.

The tokenizer normally downloads during build. Offline mirrors can supply the original cl100k_base.tiktoken file at apps/api/tokenizer/cl100k_base. The build verifies its SHA-256. A TLS-inspecting build environment can supply a trusted PEM bundle via a BuildKit secret named ca_bundle on each service.

From the root with the API environment active, install pytest and run `python -m pytest -q`. Tests generate PDFs, stub embeddings, reopen storage and check document selection. They do not call paid models. See [offline scoring](docs/EVALUATION.md#offline-scoring).

## Repository map

| Path | Responsibility |
| --- | --- |
| [apps/api/](apps/api/) | PDF ingestion endpoints, streaming chat and persistence orchestration |
| [apps/web/](apps/web/) | Document library, chat UI and trace/citation components |
| [packages/agent/](packages/agent/) | LangGraph workflow, routing and verification |
| [packages/rag/](packages/rag/) | PDF extraction, chunking, embedding and retrieval |
| [packages/shared/](packages/shared/) | SQLite database layer |

## Limitations and evaluation

This is a development prototype. The verifier checks retrieved text and rejects invalid or empty evidence with high risk, zero confidence and no citations. Structurally valid citations may still be wrong. SSE emits progress before answer text. A verifier exception ends the request with an error, while a high-risk verdict still returns the answer with its risk flag. These scores are not calibrated probabilities. No retrieval or faithfulness benchmark results are claimed yet.

There is no authentication or per-user authorization. Documents and conversations are partitioned by an `X-ARWA-Session` header: the web client generates a random id per browser and stores it in localStorage, and the API only lists, reads, deletes, chats over or returns history for rows tagged with that id. Requests without the header, and rows created before this change, share a `default` namespace. The session id is a bearer value, not a login: anyone who obtains it (for example via XSS or a shared browser profile) gets that session's documents, and clearing browser storage loses access. Deleting a document also deletes stored messages that used it. FAISS files on disk are not partitioned, so the data directory must stay private. Use one trusted local user and isolate the data directory. PDF excerpts are sent to external model providers. Use non-sensitive documents for testing; do not expose the development server publicly without authentication and access controls.

See [evaluation plan](docs/EVALUATION.md) for proposed experiments and reliability improvements.
