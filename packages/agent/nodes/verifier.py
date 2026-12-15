"""VERIFY node — assess hallucination risk and finalise citations."""

from __future__ import annotations

import json
import math
import time

from anthropic import Anthropic

from ..state import ARWAState, AgentTraceStep, Citation

_SYSTEM = (
    "You are a rigorous fact-checker. Determine whether an answer is faithfully grounded "
    "in the provided source excerpts. Be conservative — mark as 'medium' or 'high' risk "
    "if the answer makes claims not clearly supported by the sources."
)


def parse_verdict(raw: str, chunk_count: int) -> tuple[str, float, list[int]]:
    """Validate model output; never invent fallback evidence."""
    try:
        raw = raw.strip()
        if raw.startswith("```"):
            parts = raw.split("```")
            if len(parts) != 3 or parts[2].strip():
                raise ValueError("Invalid fenced JSON")
            raw = parts[1].strip()
            if raw.startswith("json"):
                raw = raw[4:].strip()
        data = json.loads(raw)
        risk = data["hallucination_risk"]
        confidence = data["confidence"]
        indices = data["cited_chunk_indices"]
        if risk not in ("low", "medium", "high"):
            raise ValueError("Invalid risk")
        if type(confidence) not in (int, float) or not math.isfinite(confidence) or not 0 <= confidence <= 1:
            raise ValueError("Invalid confidence")
        if not isinstance(indices, list) or any(type(i) is not int or not 0 <= i < chunk_count for i in indices):
            raise ValueError("Invalid evidence indices")
        if not indices:
            raise ValueError("No cited evidence")
        return risk, float(confidence), list(dict.fromkeys(indices))[:5]
    except (ValueError, TypeError, KeyError, OverflowError):
        return "high", 0.0, []


def run_verifier(state: ARWAState) -> dict:
    start = time.perf_counter()
    client = Anthropic()

    chunks = state.get("retrieved_chunks", [])
    answer = state.get("answer", "")

    if not chunks or not answer:
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        step = AgentTraceStep(
            name="VERIFY",
            status="error",
            description="Nothing to verify",
            duration_ms=elapsed_ms,
            payload=None,
        )
        return {
            "citations": [],
            "hallucination_risk": "high",
            "retrieval_confidence": 0.0,
            "status": "complete",
            "trace": list(state.get("trace", [])) + [step],
        }

    chunks_text = "\n\n".join(
        f"[{i}] {c.filename} p.{c.page} (score {c.score:.2f}):\n{c.text}"
        for i, c in enumerate(chunks)
    )

    prompt = (
        f"Answer:\n{answer}\n\n"
        f"Source chunks:\n{chunks_text}\n\n"
        "Return JSON only:\n"
        "{\n"
        '  "hallucination_risk": "low" | "medium" | "high",\n'
        '  "confidence": 0.0–1.0,\n'
        '  "cited_chunk_indices": [0-based indices of chunks the answer actually draws from],\n'
        '  "reasoning": "one sentence"\n'
        "}"
    )

    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=512,
        system=_SYSTEM,
        messages=[{"role": "user", "content": prompt}],
    )

    elapsed_ms = int((time.perf_counter() - start) * 1000)
    raw = "".join(getattr(block, "text", "") for block in response.content).strip()
    risk, confidence, cited_indices = parse_verdict(raw, len(chunks))

    citations: list[Citation] = []
    for citation_num, chunk_idx in enumerate(cited_indices[:5], start=1):
        if not (0 <= chunk_idx < len(chunks)):
            continue
        c = chunks[chunk_idx]
        citations.append(
            Citation(
                index=citation_num,
                document_id=c.document_id,
                filename=c.filename,
                page=c.page,
                excerpt=c.text[:250].strip(),
                relevance_score=round(c.score, 3),
            )
        )

    step = AgentTraceStep(
        name="VERIFY",
        status="complete" if cited_indices else "error",
        description=f"Hallucination risk: {risk.upper()}",
        duration_ms=elapsed_ms,
        payload={
            "risk": risk,
            "confidence": round(confidence, 3),
            "citations_count": len(citations),
        },
    )

    return {
        "citations": citations,
        "hallucination_risk": risk,
        "retrieval_confidence": confidence,
        "status": "complete",
        "trace": list(state.get("trace", [])) + [step],
    }
