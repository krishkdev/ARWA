"""ARWA evaluation harness.

Offline mode (default, no network, no API keys):
  * renders frozen copies of repository Markdown (eval/corpus/) into PDFs and pushes them through the real
    ingestion path (PyPDF2 extraction -> tiktoken chunking -> FAISS index ->
    rag.retriever.retrieve);
  * embeds with a deterministic local hashing embedder instead of OpenAI, so
    Recall@K measures this pipeline with a lexical embedder, not the production
    embedding model;
  * measures retrieval latency and ingestion time locally;
  * projects embedding cost from exact cl100k token counts x configurable price.

Optional modes (never run implicitly):
  --embedder openai   use text-embedding-3-large (needs OPENAI_API_KEY, billed)
  --llm               generate answers with the same prompt as the SSE endpoint,
                      run the real verifier, and judge faithfulness with a
                      separate Claude call (needs ANTHROPIC_API_KEY, billed).
                      Cost then uses the API's reported token usage.

Writes JSON and Markdown to eval/results/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import re
import statistics
import subprocess
import sys
import tempfile
import time
import unicodedata
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages"))
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from rag import retriever as rag_retriever  # noqa: E402
from rag.chunker import CHUNK_TOKENS, ENCODING, OVERLAP_TOKENS, chunk_text  # noqa: E402
from rag.indexer import build_index  # noqa: E402
from rag.ingestor import extract_text  # noqa: E402

CORPUS = ROOT / "eval" / "corpus"  # frozen snapshot, see eval/corpus/SOURCE.txt
KS = (1, 3, 5, 10)
REASON_CONTEXT_CHUNKS = 8  # apps/api/main.py builds the answer prompt from chunks[:8]
LLM_MODEL = "claude-sonnet-4-6"

# ── Text normalisation ────────────────────────────────────────────────────────

_ASCII_MAP = {"—": "-", "–": "-", "·": "-", "’": "'", "‘": "'",
              "“": '"', "”": '"', "→": "->", "←": "<-", "…": "..."}


def to_ascii(text: str) -> str:
    """Standard-14 Helvetica cannot draw box-drawing glyphs or emoji; drop them."""
    text = "".join(_ASCII_MAP.get(ch, ch) for ch in text)
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


# ── PDF rendering (no extra dependencies: PyPDF2 only) ───────────────────────

def _pdf_escape(line: str) -> str:
    return line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap(line: str, width: int) -> list[str]:
    if len(line) <= width:
        return [line]
    out, cur = [], ""
    for word in line.split(" "):
        if cur and len(cur) + 1 + len(word) > width:
            out.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}" if cur else word
    if cur:
        out.append(cur)
    return out


def render_pdf(text: str, lines_per_page: int = 50, width: int = 95) -> bytes:
    from PyPDF2 import PdfWriter
    from PyPDF2.generic import DecodedStreamObject, DictionaryObject, NameObject

    lines: list[str] = []
    for raw in to_ascii(text).splitlines():
        lines.extend(_wrap(raw.rstrip(), width) or [""])
    pages = [lines[i:i + lines_per_page] for i in range(0, len(lines), lines_per_page)] or [[""]]

    writer = PdfWriter()
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Courier")})
    for page_lines in pages:
        writer.add_blank_page(612, 792)
        page = writer.pages[-1]
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        ops = ["BT /F1 9 Tf 11 TL 30 760 Td"]
        ops += [f"({_pdf_escape(line)}) Tj T*" for line in page_lines]
        ops.append("ET")
        stream = DecodedStreamObject()
        stream.set_data("\n".join(ops).encode("latin-1"))
        page[NameObject("/Contents")] = stream
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


# ── Local hashing embedder (offline stand-in for OpenAI embeddings) ──────────

_STOP = set("a an and are as at be by can do does for from how in is it of on or the to "
            "what when where which who why with this that there any be all".split())


def _terms(text: str) -> list[str]:
    words = [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP]
    stems = [re.sub(r"(ing|ed|es|s)$", "", w) if len(w) > 4 else w for w in words]
    return stems + [f"{a}_{b}" for a, b in zip(stems, stems[1:])]


def hash_embed(texts: list[str], dim: int = 2048) -> np.ndarray:
    out = np.zeros((len(texts), dim), dtype=np.float32)
    for row, text in enumerate(texts):
        counts: dict[str, int] = {}
        for t in _terms(text):
            counts[t] = counts.get(t, 0) + 1
        for term, c in counts.items():
            h = int.from_bytes(hashlib.blake2b(term.encode(), digest_size=8).digest(), "little")
            out[row, h % dim] += (1.0 if (h >> 63) else -1.0) * (1.0 + math.log(c))
    return out


def make_embedder(kind: str):
    """Return (embed_chunks(texts), embed_query(text)) callables."""
    if kind == "hash":
        return (lambda texts: hash_embed(texts)), (lambda q: hash_embed([q]))
    if kind == "openai":
        from rag.chunker import Chunk
        from rag.embedder import embed_chunks, embed_query
        key = os.environ.get("OPENAI_API_KEY")
        if not key:
            raise SystemExit("--embedder openai requires OPENAI_API_KEY")
        return (lambda texts: embed_chunks([Chunk(i, 0, t, 0) for i, t in enumerate(texts)], api_key=key),
                lambda q: embed_query(q, api_key=key))
    raise SystemExit(f"unknown embedder {kind}")


# ── Metrics ───────────────────────────────────────────────────────────────────

def first_hit_rank(ranked_relevance: list[bool]) -> int | None:
    for i, rel in enumerate(ranked_relevance, start=1):
        if rel:
            return i
    return None


def recall_at_k(ranks: list[int | None], k: int) -> float:
    """Single labelled evidence span per query, so Recall@K == hit rate@K."""
    return sum(1 for r in ranks if r is not None and r <= k) / len(ranks)


def mrr(ranks: list[int | None]) -> float:
    return sum(1.0 / r for r in ranks if r is not None) / len(ranks)


def pct(values: list[float], q: float) -> float:
    s = sorted(values)
    return s[max(0, math.ceil(q * len(s)) - 1)]


# ── Corpus ────────────────────────────────────────────────────────────────────

def load_dataset(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def ingest_corpus(doc_paths: list[str], store_dir: str, embed_chunks_fn) -> dict:
    corpus = {}
    for rel in doc_paths:
        source = (CORPUS / rel).read_text(encoding="utf-8")
        t0 = time.perf_counter()
        pdf = render_pdf(source)
        pages, page_count = extract_text(pdf)
        chunks = chunk_text(pages)
        vectors = embed_chunks_fn([c.text for c in chunks])
        doc_id = re.sub(r"[^a-z0-9]+", "-", rel.lower()).strip("-")
        build_index(doc_id, chunks, vectors, store_dir)
        corpus[rel] = {
            "doc_id": doc_id, "page_count": page_count, "chunks": chunks, "pages": pages,
            "ingest_ms": (time.perf_counter() - t0) * 1000,
            "embedding_tokens": sum(c.token_count for c in chunks),
        }
    return corpus


def evidence_page(corpus_doc: dict, evidence: str) -> int | None:
    for p in corpus_doc["pages"]:
        if norm(evidence) in norm(p.text):
            return p.page_number
    return None


# ── Optional LLM metrics ──────────────────────────────────────────────────────

class UsageRecorder:
    """Wraps an Anthropic client and records billed token usage per call."""

    def __init__(self, client):
        self._client = client
        self.calls: list[dict] = []
        self.messages = self

    def create(self, **kwargs):
        response = self._client.messages.create(**kwargs)
        usage = getattr(response, "usage", None)
        self.calls.append({"input_tokens": getattr(usage, "input_tokens", None),
                           "output_tokens": getattr(usage, "output_tokens", None)})
        return response


_JUDGE = ("Split the ANSWER into atomic factual claims. For each claim decide whether the CONTEXT "
          "explicitly supports it. Return JSON only: {\"claims\": [{\"claim\": str, \"supported\": bool}]}")


def run_llm_item(item: dict, hits: list, corpus: dict, client) -> dict:
    """One answer + verifier + judge, mirroring apps/api/main.py's prompt."""
    from agent.nodes import verifier as verifier_mod
    from agent.state import RetrievedChunk

    used = hits[:REASON_CONTEXT_CHUNKS]
    fname = {v["doc_id"]: k for k, v in corpus.items()}
    context = "\n\n".join(f"[{i + 1}] {fname[h.document_id]} p.{h.page_number}:\n{h.text}"
                          for i, h in enumerate(used)) or "No relevant context found."
    system = ("You are ARWA, a grounded research assistant. Answer the user's question using only the "
              "provided context. Be concise and accurate. If the context does not contain the answer, "
              "say so honestly.")
    t0 = time.perf_counter()
    response = client.messages.create(model=LLM_MODEL, max_tokens=2048, system=system, messages=[
        {"role": "user", "content": f"Context:\n{context}\n\nQuestion: {item['question']}"}])
    answer = "".join(getattr(b, "text", "") for b in response.content).strip()

    state = {"answer": answer, "trace": [], "retrieved_chunks": [
        RetrievedChunk(text=h.text, document_id=h.document_id, filename=fname[h.document_id],
                       page=h.page_number, score=h.relevance_score) for h in used]}
    original = verifier_mod.Anthropic
    verifier_mod.Anthropic = lambda *a, **kw: client
    try:
        verdict = verifier_mod.run_verifier(state)
    finally:
        verifier_mod.Anthropic = original
    latency_ms = (time.perf_counter() - t0) * 1000

    evidence = norm(item["evidence"])
    by_excerpt = {(h.document_id, norm(h.text[:250])): h for h in used}
    citation_supported = []
    for c in verdict["citations"]:
        chunk = by_excerpt.get((c.document_id, norm(c.excerpt)))
        citation_supported.append(bool(chunk and evidence in norm(chunk.text)))

    judge = client.messages.create(model=LLM_MODEL, max_tokens=1024, system=_JUDGE, messages=[
        {"role": "user", "content": f"CONTEXT:\n{context}\n\nANSWER:\n{answer}"}])
    raw = "".join(getattr(b, "text", "") for b in judge.content).strip()
    try:
        claims = [c["supported"] for c in json.loads(raw.strip("`").removeprefix("json"))["claims"]]
        claims = [c for c in claims if type(c) is bool]
    except (ValueError, KeyError, TypeError):
        claims = None  # judge failure is reported, never counted as support
    return {"answer": answer, "risk": verdict["hallucination_risk"],
            "citation_supported": citation_supported, "claim_supported": claims,
            "llm_latency_ms": latency_ms}


# ── Main ──────────────────────────────────────────────────────────────────────

def git_rev() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
    except Exception:
        return "unknown"


def evaluate(args) -> dict:
    dataset = load_dataset(Path(args.dataset))
    embed_chunks_fn, embed_query_fn = make_embedder(args.embedder)
    docs = sorted({item["doc"] for item in dataset})

    with tempfile.TemporaryDirectory() as store:
        corpus = ingest_corpus(docs, store, embed_chunks_fn)
        all_ids = [corpus[d]["doc_id"] for d in docs]
        original_embed = rag_retriever.embed_query
        rag_retriever.embed_query = lambda q, api_key=None: embed_query_fn(q)
        client = None
        if args.llm:
            if not os.environ.get("ANTHROPIC_API_KEY"):
                raise SystemExit("--llm requires ANTHROPIC_API_KEY")
            from anthropic import Anthropic
            client = UsageRecorder(Anthropic())
        try:
            cases, invalid = [], []
            for item in dataset:
                doc = corpus[item["doc"]]
                page = evidence_page(doc, item["evidence"])
                ev = norm(item["evidence"])
                if not any(ev in norm(c.text) for c in doc["chunks"]):
                    invalid.append({"id": item["id"], "reason": "evidence not found in ingested chunks"})
                    continue
                case = {"id": item["id"], "doc": item["doc"], "evidence_page": page,
                        "query_embedding_tokens": len(ENCODING.encode(item["question"]))}
                for scope, ids in (("scoped", [doc["doc_id"]]), ("all_docs", all_ids)):
                    t0 = time.perf_counter()
                    hits = rag_retriever.retrieve(item["question"], ids, store, top_k=max(KS))
                    case[f"{scope}_latency_ms"] = (time.perf_counter() - t0) * 1000
                    rels = [ev in norm(h.text) for h in hits]
                    rank = first_hit_rank(rels)
                    case[f"{scope}_rank"] = rank
                    if scope == "all_docs":
                        case["page_label_correct"] = (hits[rank - 1].page_number == page) if rank else None
                        prompt = "\n\n".join(h.text for h in hits[:REASON_CONTEXT_CHUNKS]) + item["question"]
                        case["reason_prompt_tokens_cl100k"] = len(ENCODING.encode(prompt))
                        if client:
                            case.update(run_llm_item(item, hits, corpus, client))
                cases.append(case)
        finally:
            rag_retriever.embed_query = original_embed

    n = len(cases)
    if not n:
        raise SystemExit("no valid evaluation cases")
    retrieval = {}
    for scope in ("scoped", "all_docs"):
        ranks = [c[f"{scope}_rank"] for c in cases]
        lat = [c[f"{scope}_latency_ms"] for c in cases]
        retrieval[scope] = {**{f"recall@{k}": round(recall_at_k(ranks, k), 4) for k in KS},
                            "mrr": round(mrr(ranks), 4),
                            "latency_ms_p50": round(statistics.median(lat), 3),
                            "latency_ms_p95": round(pct(lat, 0.95), 3)}
    labelled = [c["page_label_correct"] for c in cases if c["page_label_correct"] is not None]

    ingest_tokens = sum(d["embedding_tokens"] for d in corpus.values())
    query_tokens = sum(c["query_embedding_tokens"] for c in cases)
    reason_tokens = [c["reason_prompt_tokens_cl100k"] for c in cases]
    cost = {
        "prices_usd_per_mtok": {"embedding": args.price_embed, "llm_input": args.price_llm_in,
                                "llm_output": args.price_llm_out},
        "embedding_tokens_ingest_cl100k": ingest_tokens,
        "embedding_tokens_queries_cl100k": query_tokens,
        "projected_embedding_usd": round((ingest_tokens + query_tokens) * args.price_embed / 1e6, 6),
        "reason_prompt_tokens_cl100k_mean": round(statistics.mean(reason_tokens), 1),
        "note": ("Embedding counts use cl100k_base (the text-embedding-3 tokenizer). Reason prompt "
                 "tokens are a cl100k proxy for one Claude call; Claude's tokenizer differs and "
                 "planner/verifier calls and output tokens are excluded. Projections, not billed amounts."),
    }

    llm = {"measured": False, "reason": "not requested (--llm not set); no paid LLM calls were made"}
    if client:
        cit = [x for c in cases for x in c["citation_supported"]]
        judged = [c for c in cases if c["claim_supported"] is not None]
        claims = [x for c in judged for x in c["claim_supported"]]
        calls = client.calls
        tin = sum(c["input_tokens"] or 0 for c in calls)
        tout = sum(c["output_tokens"] or 0 for c in calls)
        llm = {"measured": True, "model": LLM_MODEL, "calls": len(calls),
               "citation_precision_evidence_match": round(sum(cit) / len(cit), 4) if cit else None,
               "citations_total": len(cit),
               "faithfulness_llm_judged": round(sum(claims) / len(claims), 4) if claims else None,
               "judge_failures": n - len(judged),
               "risk_counts": {r: sum(c["risk"] == r for c in cases) for r in ("low", "medium", "high")},
               "llm_latency_ms_p50": round(statistics.median(c["llm_latency_ms"] for c in cases), 1),
               "llm_latency_ms_p95": round(pct([c["llm_latency_ms"] for c in cases], 0.95), 1),
               "input_tokens": tin, "output_tokens": tout,
               "llm_usd_from_reported_usage": round((tin * args.price_llm_in + tout * args.price_llm_out) / 1e6, 6),
               "note": ("Citation precision counts a citation as supported only if the cited chunk "
                        "contains the labelled evidence span (a lower bound). Faithfulness is judged "
                        "by an LLM, not by humans.")}

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_commit": git_rev(), "python": platform.python_version(), "platform": platform.platform(),
        "embedder": args.embedder,
        "dataset": {"path": os.path.relpath(args.dataset, ROOT).replace("\\", "/"), "queries": n,
                    "invalid": invalid,
                    "documents": {d: {"pages": corpus[d]["page_count"], "chunks": len(corpus[d]["chunks"])}
                                  for d in docs}},
        "config": {"chunk_tokens": CHUNK_TOKENS, "overlap_tokens": OVERLAP_TOKENS, "ks": list(KS),
                   "relevance": "a retrieved chunk is relevant if it contains the labelled evidence span"},
        "retrieval": retrieval,
        "page_attribution_accuracy": round(sum(labelled) / len(labelled), 4) if labelled else None,
        "ingest_ms_per_doc": {d: round(corpus[d]["ingest_ms"], 1) for d in docs},
        "cost": cost,
        "llm_metrics": llm,
        "cases": cases,
    }


def to_markdown(r: dict) -> str:
    lines = [f"# ARWA evaluation ({r['embedder']} embedder)", "",
             f"Generated {r['generated_at']} at commit `{r['git_commit']}` on Python {r['python']}.", "",
             f"Dataset: `{r['dataset']['path']}`, {r['dataset']['queries']} queries over "
             f"{len(r['dataset']['documents'])} repository documents rendered to PDF "
             f"({', '.join(f'{d}: {v['pages']} pages / {v['chunks']} chunks' for d, v in r['dataset']['documents'].items())}).",
             f"Invalid items: {len(r['dataset']['invalid'])}.", "",
             "| Scope | " + " | ".join(f"Recall@{k}" for k in r["config"]["ks"]) + " | MRR | p50 ms | p95 ms |",
             "|---" * (len(r["config"]["ks"]) + 4) + "|"]
    for scope, m in r["retrieval"].items():
        lines.append(f"| {scope} | " + " | ".join(f"{m[f'recall@{k}']:.3f}" for k in r["config"]["ks"])
                     + f" | {m['mrr']:.3f} | {m['latency_ms_p50']:.2f} | {m['latency_ms_p95']:.2f} |")
    c = r["cost"]
    lines += ["", f"Page attribution accuracy of the first relevant chunk: {r['page_attribution_accuracy']}.",
              f"Ingestion ms per document: {r['ingest_ms_per_doc']}.", "",
              f"Projected embedding cost: {c['embedding_tokens_ingest_cl100k']} ingest + "
              f"{c['embedding_tokens_queries_cl100k']} query tokens = ${c['projected_embedding_usd']} at "
              f"${c['prices_usd_per_mtok']['embedding']}/MTok. Mean answer-prompt size "
              f"{c['reason_prompt_tokens_cl100k_mean']} cl100k tokens (proxy). {c['note']}", "",
              "## LLM-dependent metrics", ""]
    llm = r["llm_metrics"]
    if not llm["measured"]:
        lines.append(f"Not measured: {llm['reason']}. Citation precision, faithfulness and LLM cost are unknown.")
    else:
        lines += [f"- {k}: {v}" for k, v in llm.items() if k != "measured"]
    lines += ["", "Caveats: the hash embedder is lexical and offline; numbers do not describe "
              "text-embedding-3-large. Small corpus; treat as a regression baseline, not a benchmark.", ""]
    return "\n".join(lines)


def main(argv=None) -> dict:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--dataset", default=str(ROOT / "eval" / "dataset.jsonl"))
    p.add_argument("--embedder", choices=("hash", "openai"), default="hash")
    p.add_argument("--llm", action="store_true", help="billed: run answer/verifier/judge with Claude")
    p.add_argument("--out", default=str(ROOT / "eval" / "results"))
    p.add_argument("--price-embed", type=float, default=float(os.environ.get("ARWA_PRICE_EMBED", 0.13)),
                   help="USD per million embedding tokens (verify current pricing)")
    p.add_argument("--price-llm-in", type=float, default=float(os.environ.get("ARWA_PRICE_LLM_IN", 3.0)),
                   help="USD per million LLM input tokens (verify current pricing)")
    p.add_argument("--price-llm-out", type=float, default=float(os.environ.get("ARWA_PRICE_LLM_OUT", 15.0)),
                   help="USD per million LLM output tokens (verify current pricing)")
    args = p.parse_args(argv)
    result = evaluate(args)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"{'llm' if args.llm else 'offline'}-{args.embedder}"
    (out / f"{stem}.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    (out / f"{stem}.md").write_text(to_markdown(result), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("retrieval", "page_attribution_accuracy", "llm_metrics")}, indent=2))
    return result


if __name__ == "__main__":
    main()
