# ARWA — Document Research Assistant

An experimental retrieval-augmented research assistant for querying PDF collections with page-level citations, streamed answers and visible execution traces.

## Features

- PDF ingestion (up to 50 MB per file), page-aware text chunking and OpenAI embeddings.
- Persistent per-document FAISS indexes and SQLite-backed document and conversation storage.
- Planning, retrieval, reasoning and verification stages with a bounded low-confidence retrieval retry in the LangGraph implementation.
- Claude-generated answers and source verification, with server-sent events (SSE) for streaming responses and stage updates.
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

The checked-in Compose file references Dockerfiles that are not present on the main branch; use the local development instructions until container support is completed.

## Repository map

| Path | Responsibility |
| --- | --- |
| [apps/api/](apps/api/) | PDF ingestion endpoints, streaming chat and persistence orchestration |
| [apps/web/](apps/web/) | Document library, chat UI and trace/citation components |
| [packages/agent/](packages/agent/) | LangGraph workflow, routing and verification |
| [packages/rag/](packages/rag/) | PDF extraction, chunking, embedding and retrieval |
| [packages/shared/](packages/shared/) | SQLite database layer |

## Limitations and evaluation

This is a development prototype. The verifier uses model-generated confidence and truncated source excerpts; fallback citations are not guaranteed to support an answer. These scores are not calibrated probabilities. No retrieval or faithfulness benchmark results are claimed yet.

PDF excerpts are sent to external model providers. Use non-sensitive documents for testing; do not expose the development server publicly without authentication and access controls.

See [evaluation plan](docs/EVALUATION.md) for proposed experiments and reliability improvements.
