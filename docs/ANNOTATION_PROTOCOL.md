# Evaluation & annotation protocol (frozen before held-out scoring)

Agreed 2026-11-25 after external review. Changes after the held-out run must be reported as
changes, never silently applied.

## 1. S (semantic conflict) — three sets, three purposes

| set | size | who | used for | may tune on it? |
|---|---|---|---|---|
| dev (`label_sheet_v1.csv`) | 100 | 1 labeller; first 20 also by a 2nd person as a calibration pilot | choose S version, thresholds, abstention policy; error analysis | yes |
| held-out (`label_sheet_heldout_v1.csv`) | 150, programme families disjoint from dev | labeller A all 150; labeller B the preselected 50 (`*_labeller2.csv`) | the reported S result | **no** |
| seed trace (`seed_trace_checklist.csv`) | 29 seed pairs, verified first | verifier | where verified conflicts are lost upstream (diagnostic recall) | no |

**Freeze before held-out scoring:** model checkpoint + revision, sentence selection (k), alignment
gate (type + threshold), direction aggregation, lo / hi / ent_hi, abstention policy. Record them
in `data/pt_nli/frozen_s_config.json` with the code commit. Score the held-out set once.

### Labels
- **C** conflict: both clauses, read in full, cannot both be followed for the same people,
  procedure and period. Write the two conflicting spans in EVIDENCE.
- **N** no conflict: give the reason in EVIDENCE (compatible / different programme or
  population / different procedure / one adds to the other).
- **X** insufficient text: the operative sentence is missing, cut, or unreadable (OCR).
- **?** labeller unsure despite readable text. (X and ? are different and reported separately.)

Labellers never see model scores, tiers, or the other labeller's sheet. On the dev sheet
(older format) put the evidence spans in NOTE.

### Agreement and reporting
- Report **pre-adjudication** raw agreement, Cohen's κ and the 4×4 label confusion on the 50
  double-labelled pairs; then adjudicate with the cited spans.
- Report, all as k/n: precision of S=true; recall over **all** gold C (abstentions count as
  misses); share decided (not unknown); error rate among decided; per tier.
- The dev set is stratified by v1 score: dev numbers describe that sample only.

### S=false criterion (implemented)
"false" only with positive evidence on aligned text: an aligned sentence pair with strong
entailment (≥ ent_hi in either direction) and low contradiction both ways. No aligned pair,
neutral output, an omitted exception or unreadable text → **unknown**.

## 2. Final rule (S ∧ T ∧ ¬U) — isolate U before graph edges
- U=true means **an applicable override exists**. One-scope prototype: any unresolved scope or
  saving clause → U unknown.
- T is decided from applicability evidence **before** applying the override; repeal dates are
  not used to close T for the pair being evaluated.
- Required before adding contradiction edges: at least one source-verified case with
  S=true, T=true, U=true (decision flips to false) **and** one with S=true, T=true, U=false
  (live), plus the disjoint-period case (SW_002: S=true, T=false). Report S vs S∧T vs S∧T∧¬U on
  these. Candidates: `04c_u_candidates.py` output, verified by a person.

## 3. Retrieval benchmark (Unmochon-300)
- Report through **top 5** (Hit@1/3/5, MRR@5, complete-evidence@5); no claims at 10.
- Pools = top-5 from **every retrieval variant compared** (dense, BM25, live hybrid system,
  NFC-normalised BM25) + source clause. Full review starts only after these pools exist.
- `verified_missing`: zero Y in the pool is not enough. The verifier searches the index
  independently (aliases, spelling variants, alternate editions) and records the queries used.
- Unicode fix is a controlled ablation: same questions, same qrels, same index records; only
  the normalisation changes.
- Freeze the experiment, not just the gold: corpus/index fingerprint, family map, query ids,
  model revisions, preprocessing version, depths, thresholds, code commit.
