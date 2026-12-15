# Evaluation plan

Proposed work, not completed experiments.

## Benchmark design

Create a versioned corpus of public or synthetic documents with labeled question-answer pairs and supporting page/span references. Include multi-document questions, unanswerable questions, conflicting evidence and prompt injection embedded in PDFs. Keep development and test questions separate.

Compare direct prompting where context fits, basic top-k RAG, and the current planning/retrieval/verification pipeline using the same model and comparable token budgets.

| Metric | Measurement |
| --- | --- |
| Retrieval recall@k | Fraction of labeled evidence recovered |
| Citation precision | Fraction of returned citations that support a corresponding claim |
| Claim support | Fraction of answer claims supported by source evidence |
| Abstention | Precision and recall for unanswerable questions |
| Latency | p50/p95 end-to-end and time to first token |
| Cost | Input/output token counts and dated provider pricing per question |

Report sample size, model versions, retrieval settings, failures and per-category results. Include manual review of a labeled subset instead of treating LLM judgments as ground truth.

## Reliability work

- [ ] Reject malformed verifier output or abstain rather than returning unsupported fallback citations.
- [ ] Validate citation indices, associate each citation with a claim, and verify full relevant passages.
- [ ] Calibrate any confidence score on labeled validation data.
- [ ] Test bounded retrieval retries and distinguish tool stubs from working tools.
- [ ] Test upload limits, empty/scanned PDFs, persistence and interrupted streams.
- [ ] Add reproducible setup tests and restore container build support.
- [ ] Add authentication and document-level authorization before shared deployment.

## Offline scoring

Run `python evaluate.py traces.jsonl -k 5` with one object per query. Use stable document/page/chunk identifiers in relevant and ranked retrieved. Judge each citation against the cited excerpt and each atomic answer claim against the source independently of verifier confidence. Record end-to-end latency through the final event and actual billed USD, or null when unknown. This schema example is a test fixture.

```json
{"relevant":["d1:p2:c0"],"retrieved":["d1:p2:c0"],"citation_supported":[true],"claim_supported":[true,false],"latency_ms":120,"cost_usd":null}
```

Recall is the mean fraction of distinct relevant IDs found in the first K ranks across queries with positives. Citation precision and faithfulness pool boolean judgments across queries. Empty denominators give null. P95 uses nearest rank. Any unknown cost makes the aggregate unknown. Retain refusals and failures in the case log and report coverage separately so abstentions cannot inflate quality claims. Keep traces outside Git.
