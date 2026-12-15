"""Offline checks for the evaluation harness. No network, no API keys."""
import json
from types import SimpleNamespace

import numpy as np

from eval import run_eval


def test_metric_helpers():
    ranks = [1, 3, None, 2]
    assert run_eval.recall_at_k(ranks, 1) == 0.25
    assert run_eval.recall_at_k(ranks, 3) == 0.75
    assert run_eval.mrr(ranks) == (1 + 1 / 3 + 1 / 2) / 4
    assert run_eval.first_hit_rank([False, True, True]) == 2
    assert run_eval.first_hit_rank([False]) is None
    assert run_eval.pct([5, 1, 3, 2, 4], 0.95) == 5


def test_hash_embedder_is_deterministic_and_lexical():
    a, b, c = run_eval.hash_embed(["maximum upload size", "maximum upload size", "teal colour"])
    assert np.array_equal(a, b)
    assert float(a @ b) > float(a @ c)


def test_rendered_pdf_round_trips_through_ingestion():
    text = "Title (draft)\n" + "\n".join(f"line {i} — alpha beta" for i in range(120))
    pages, count = run_eval.extract_text(run_eval.render_pdf(text, lines_per_page=50))
    assert count == 3
    joined = run_eval.norm(" ".join(p.text for p in pages))
    assert "title (draft)" in joined and "line 119 - alpha beta" in joined


def _fake_client():
    def create(**kwargs):
        system = kwargs.get("system", "")
        if "fact-checker" in system:
            text = json.dumps({"hallucination_risk": "low", "confidence": 0.9, "cited_chunk_indices": [0]})
        elif "atomic factual claims" in system:
            text = json.dumps({"claims": [{"claim": "x", "supported": True}]})
        else:
            text = "stub answer"
        return SimpleNamespace(content=[SimpleNamespace(text=text)],
                               usage=SimpleNamespace(input_tokens=10, output_tokens=2))
    return SimpleNamespace(messages=SimpleNamespace(create=create))


def test_offline_run_and_mocked_llm_path(tmp_path, monkeypatch):
    # Offline run on the checked-in dataset: every label must resolve to a chunk.
    result = run_eval.main(["--out", str(tmp_path)])
    assert result["dataset"]["invalid"] == []
    assert result["dataset"]["queries"] == 24
    assert result["llm_metrics"]["measured"] is False
    assert (tmp_path / "offline-hash.md").exists()

    # LLM path wiring with a stub client (exercises code only; not a measurement).
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture")
    import anthropic
    monkeypatch.setattr(anthropic, "Anthropic", lambda *a, **kw: _fake_client())
    dataset = tmp_path / "one.jsonl"
    dataset.write_text(json.dumps({"id": "q", "doc": "README.md", "question": "maximum PDF upload size",
                                   "evidence": "up to 50 MB per file"}) + "\n")
    llm = run_eval.main(["--dataset", str(dataset), "--llm", "--out", str(tmp_path)])["llm_metrics"]
    assert llm["measured"] is True and llm["calls"] == 3
    assert llm["input_tokens"] == 30 and llm["faithfulness_llm_judged"] == 1.0
    assert llm["citations_total"] == 1
