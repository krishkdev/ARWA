# ARWA evaluation (hash embedder)

Generated 2026-12-15T08:21:21+00:00 at commit `7beaf9e` on Python 3.12.3.

Dataset: `eval/dataset.jsonl`, 24 queries over 3 repository documents rendered to PDF (EVALUATION.md: 2 pages / 2 chunks, README.md: 3 pages / 2 chunks, claude.md: 9 pages / 6 chunks).
Invalid items: 0.

| Scope | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | p50 ms | p95 ms |
|---|---|---|---|---|---|---|---|
| scoped | 0.708 | 0.958 | 1.000 | 1.000 | 0.830 | 0.42 | 0.68 |
| all_docs | 0.625 | 0.833 | 0.875 | 1.000 | 0.751 | 0.47 | 0.72 |

Page attribution accuracy of the first relevant chunk: 0.5.
Ingestion ms per document: {'EVALUATION.md': 18.6, 'README.md': 8.9, 'claude.md': 26.5}.

Projected embedding cost: 5412 ingest + 273 query tokens = $0.000739 at $0.13/MTok. Mean answer-prompt size 4429.2 cl100k tokens (proxy). Embedding counts use cl100k_base (the text-embedding-3 tokenizer). Reason prompt tokens are a cl100k proxy for one Claude call; Claude's tokenizer differs and planner/verifier calls and output tokens are excluded. Projections, not billed amounts.

## LLM-dependent metrics

Not measured: not requested (--llm not set); no paid LLM calls were made. Citation precision, faithfulness and LLM cost are unknown.

Caveats: the hash embedder is lexical and offline; numbers do not describe text-embedding-3-large. Small corpus; treat as a regression baseline, not a benchmark.
