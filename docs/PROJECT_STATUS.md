# Unmochon: project status (handoff for the next session)

Bangla/English/Banglish clause-level search over Bangladesh government policy PDFs
(Social Welfare, Agriculture, Disaster Management). ULAB CSE capstone.

## How it works (as built)
- Offline: 523 PDFs → OCR (digital text ≥0.6, else Tesseract ≥0.5, else ApsisOCR, 300 DPI, word boxes)
  → layout filter (LiLT for SW, rules for AG/DM) → clause split → 14,906 clauses
  (SW 3,309 · AG 7,439 · DM 4,158) → BM25 pickle + BAAI/bge-m3 vectors in ChromaDB.
- Online (`UI/app.py`): translate to Bangla (English: NLLB-200 + dictionary; Banglish: Ollama qwen2.5)
  → BM25 + BGE-M3 → RRF (k=60) → union pool (top 30 hybrid + top 30 dense) → BAAI/bge-reranker-v2-m3
  with document title → confidence gate 0.7676 (chosen on dev by balanced accuracy; below it the clause
  is still shown with a "not verified" warning) → rule extractors → conflict check (confidence ≥0.85)
  → PDF.js highlight + explanation + browser voice. Settings: `config/reranker.json`
  (`{"model": "BAAI/bge-reranker-v2-m3", "pool": "union", "title": true, "numbers": false, "threshold": 0.7676, "enabled": true}`).
- PT-NLI contradiction detection (offline, not wired into search): see `docs/REVIEW_BRIEF.md`.
  210,879 candidate pairs → 6,562 after prefilter; S (mDeBERTa NLI) not human-labelled;
  T unknown for all pairs (no dates); U detector passes 16/16 fixtures but not run on all pairs.
  No verified contradictions yet.
- GovKG (`data/govkg/govkg.json`): 15,579 nodes, 15,228 edges, 0 contradiction edges. The app does not read it.

## Evaluation (real, `benchmarks/dataset300/`)
300 questions, dev / held-out split by document family. 53 held-out answerable questions:

| Method | Hit@1 | Hit@5 | MRR@5 | nDCG@10 | PDF@1 | Time |
|---|---|---|---|---|---|---|
| BM25 | 32.1% | 50.9% | 0.393 | 0.466 | 43.4% | 0.04 s |
| BGE-M3 | 43.4% | 71.7% | 0.540 | 0.629 | 67.9% | 0.02 s |
| Hybrid RRF | 41.5% | 69.8% | 0.542 | 0.623 | 60.4% | 0.07 s |
| Unmochon | 66.0% | 84.9% | 0.739 | 0.779 | 79.2% | 0.72 s |

McNemar (Hit@1): vs BGE-M3 15/3, p=0.0075; vs Hybrid 15/2, p=0.0023. Hit@5 vs BGE-M3 p=0.065 (not significant).
Typos (Hit@5): Unmochon 90.2→61.0, BM25 65.9→22.0. Out of scope: unrelated 15/15 flagged, not-in-PDFs 7/10.
The poster's LaBSE / mE5-large / Hybrid+reranker rows were placeholders, NOT results.

## Commands (Windows cmd)
Set the model cache first in every window:
`set HF_HOME=<project>\model_cache\huggingface`, `set HF_HUB_CACHE=%HF_HOME%\hub`, `set TRANSFORMERS_CACHE=%HF_HOME%\hub`
- Comparison run: `python benchmarks/dataset300/eval_known_item.py --out-dir results\other_models --extra-models intfloat/multilingual-e5-large sentence-transformers/LaBSE`
- Tables: `python benchmarks/dataset300/show_results.py results\poster_eval_v5 --others results\other_models [--engines results\engine_compare.csv]`
- App: `set PYTHONPATH=src` then `python run_unmochon.py` → http://127.0.0.1:8000 (Ollama running for Banglish)

## Open items (priority order)
1. Index at home: the ChromaDB index (`chromedb_v3`) was on the uni PC's C: drive. Rebuild or copy it first.
2. Real numbers for LaBSE / mE5-large / plain reranker (replace the poster placeholders).
3. Search-engine comparison (Google/Yahoo/Bing/sai.bd): judge by hand in `results/engine_compare.csv`.
4. PT-NLI: label 100 S pairs, fill document dates for T, run U on all pairs, report accuracy; then show
   verified contradictions in the app.
5. Web/agentic search for out-of-scope questions (`benchmarks/dataset300/eval_web.py`), report only if measured.
6. Final report + demo script; abstract must say BGE-M3 + cross-encoder reranker + PT-NLI.

Rules: no invented numbers; nothing tuned on held-out questions; never commit the Google Form export
(e-mails), `.env`, `.pkl`, `.wav`, `model_cache/`; explain in simple step-by-step language.
