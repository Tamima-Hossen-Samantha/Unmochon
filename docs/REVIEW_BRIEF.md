# Unmochon — technical review brief (2026-11-25)

Purpose: an independent reviewer should be able to judge the design decisions, the
evidence behind each claim, and the plan, without access to the code. Every number
below comes from a run on the project's own data unless marked otherwise. Where
something is unverified or a known weakness, it says so.

---

## 0. Project in one paragraph

Unmochon is a thesis project: a search engine over Bangladesh government policy documents
(mostly Bangla, many scanned/OCR'd) for three ministries — Social Welfare (SW),
Agriculture (AG), Disaster Management (DM). It retrieves the clause that answers a
citizen's question and opens the PDF at that clause. The research core is **PT-NLI**:
automatically detecting contradictions between policy clauses, under a three-valued rule
(true / false / unknown), where missing evidence must never become "true".

**Corpus (frozen index v3, measured):** 14,906 clauses from 523 documents.
SW 3,309 · AG 7,439 · DM 4,158 clauses. Embeddings: BAAI/bge-m3 (1024-dim) in ChromaDB.
Keyword search: BM25. Every clause has a page bounding box. `program_name` metadata is
present on only 8,628/14,906 clauses (58%). Hardware for model runs: one RTX 3060.

Two workstreams are active:
- **A. Unmochon-300**: a benchmark to prove whether search works (supervisor's request).
- **B. PT-NLI**: the contradiction-detection pipeline.

---

## A. Unmochon-300 retrieval & routing benchmark

### A.1 Why
Before this, the only evidence was a 15-question pilot (MRR 0.878). There was a 240-slot
benchmark framework in the repo, but every slot was empty: no ground truth existed.

### A.2 Composition (300 questions, all drafted)

| case_type | n | detail | correct system behaviour |
|---|---|---|---|
| answerable | 180 | 60 per ministry | retrieve the gold clause(s) |
| misspelled | 45 | 15 per ministry; typo / phonetic / Banglish variants of answerable questions | same gold as the original (paired comparison) |
| multi_evidence | 15 | 5 per ministry; e.g. "what changed 2013 vs 2025" | gold from ≥2 documents |
| verified_missing | 30 | government questions believed NOT in the index (10 SW-adjacent, 5 AG, 5 DM, 10 other ministries e.g. passport, NID, land mutation) | ask user permission to research the web |
| unrelated | 30 | not about government at all | decline as out of scope |

Split (rebalanced 2026-11-25 after review): dev 193 / heldout 107; heldout answerable SW 21 / AG 20 / DM 20 (the first hash-only split gave 24 / 13 / 17, too thin for AG). The split is by **programme family** so editions of one
programme (e.g. 2013 and 2025 policy) never straddle dev/heldout. Family = programme name
if present, else derived from doc_id (year-free, bracket-free first 4 words, plus a
keyword map for programmes with many titles, e.g. all TR / Kabikha / EGPP documents).

### A.3 How gold is built (the defensibility argument)
1. **Sampling**: 90 clauses per ministry, round-robin across families, ranked by
   citizen-relevant terms; boilerplate/finance memos down-weighted.
2. **Drafting**: questions written by an LLM (Claude) in citizen phrasing, told not to copy
   clause wording. The source clause is provenance only, not automatically gold.
3. **Pooling** (independent of the drafter): per question, union of dense top-5 + BM25 top-5
   + the source clause (+ comparison documents for multi_evidence). Avg ~9 candidates.
4. **Human review** in Excel: RELEVANT Y/N per candidate; QUESTION_OK Y/N/E(edit)/M(moved:
   sensible but nothing answers it → becomes verified_missing); ANSWER; REVIEWER.
   A validator refuses incomplete or inconsistent rows (e.g. multi_evidence needs Y clauses
   from ≥2 documents; verified_missing must have 0 Y).
5. **Freeze**: gold file sha256 recorded; scorer refuses a changed gold.
6. **Metrics** (all reported as k/n): Hit@1/3/10, MRR, complete-evidence@3/10,
   correct-action, false-decline, unnecessary-permission, ministry-mismatch; misspelled rows
   reported as a paired delta vs their originals; routing accuracy for missing/unrelated.

Known limitation stated in the report: pooled gold can miss relevant clauses no lane
retrieved (TREC pooling bias); questions are LLM-drafted, human-verified.

### A.4 Status
- 300 questions drafted; review sheets generated: SW 1,044 rows, AG 613, DM 643 (2,300 total).
- **Human review: not started.** No retrieval metric exists yet.

### A.5 Findings while building it (data problems, all measured)
1. **Index is stale vs the corpus.** The SW clause CSV has 4,136 clauses; the index has 3,309.
   12 of 41 sampled SW source clauses (mostly 2024–2026 webpages/gazettes) are not indexed;
   15 of 60 SW answerable questions point at missing clauses (review code M handles them).
2. **Mixed Unicode.** Bangla য়/ড়/ঢ় are stored both precomposed (U+09DF) and decomposed
   (U+09AF U+09BC). In a 270-clause sample, text is 265 decomposed / 2 precomposed / 3 neither;
   several doc_ids differ only in this. The live BM25 tokenizer does not NFC-normalise. The size of the retrieval effect is NOT yet
   measured (an earlier "~98% of matches missed" estimate was an extrapolation from character
   counts, withdrawn); it will be measured as a paired before/after run. Fix planned AFTER
   the first baseline score so the improvement can be measured.
3. **Mislabelled documents**: e.g. a Social Welfare citizen charter tagged Agriculture.

---

## B. PT-NLI contradiction pipeline

### B.0 Decision rule (implemented, unit-tested)
A pair of clauses is a live contradiction iff
**S** (semantic conflict) = true **AND** **T** (time windows overlap) = true **AND**
**U** = false, where **U=true means an applicable override (supersession/repeal) exists** between the two clauses.
- decision = false if S=false OR T=false OR U=true
- decision = true only if S=true AND T=true AND U=false
- otherwise unknown.
A record contract (dataclasses) enforces this on every write; records whose stored decision
contradicts the rule are rejected.

### B.1 Candidate generation (rebuilt — the original script was lost)
For every clause, top-10 cross-document neighbours from two lanes:
- dense: cosine on the embeddings already stored in Chroma (no model reload);
- BM25: a sparse-matrix re-implementation whose scores equal rank_bm25.BM25Okapi on the
  clause's unique tokens (unit-tested for equality).
Same-document hits are excluded before taking top-K. Result: **297,897 directional hits →
210,879 unique cross-document pairs** (dense 149,060 lines, BM25 148,837; 25 min total).

### B.2 Prefilter (no model)
Most of 210,879 pairs are "same topic", not conflicts. Rules:
- drop pairs touching documents that *record* decisions rather than *set* rules: annual reports,
  allocation/budget orders, procurement and work plans (regex on doc_id/family; a bug where
  "বিক্রয়" (sale) matched "ক্রয়" (purchase) was caught by a test and fixed);
- both clauses must be "normative": ≥2 rule markers (হবে, পাবেন, যোগ্য, শর্ত, টাকা, বয়স,
  বাতিল, নিষিদ্ধ, জরিমানা, …) and digit ratio ≤ 0.25 (excludes tables);
- tiers: **T1** same programme family, different document; **T2** same ministry, other family,
  dense rank ≤ 3; **T3** cross-ministry, dense rank ≤ 2.

| version | T1 | T2 | T3 | kept |
|---|---|---|---|---|
| prefilter v1 | 9,327 | 4,710 | 680 | 14,717 / 210,879 |
| prefilter v2 (adds non-policy exclusion) | **2,051** | **3,888** | **623** | **6,562 / 210,879** |

In v1, 4,633 of 9,327 T1 pairs (50%) were AG annual report vs annual report — the reason for
v2. Top v2 T1 families are real policy editions: TR (520), EGPP (289), institutional SW (222),
fertilizer-dealer policy 2009 vs 2025 (220), agricultural marketing policy (155),
disability (154), …

### B.3 U — supersession / repeal (rule-based, high precision)
- Detector: repeal construction must bind a repeal verb (রহিত/বাতিল) to an instrument noun in
  one affirmative sentence; rejects conditionals, authority references, beneficiary-level
  cancellations, cross-sentence matches. **16/16 fixture tests pass on the real index.**
- Target resolver: from the repeal sentence, extracts year + programme code + instrument type
  and proposes target documents. On the reference case it returns exactly the two expected
  2013 disability documents (**PASS**). U stays "unknown" until target identity and scope
  (incl. saving clauses) are verified — the resolver only proposes.
- Not yet run across all 6,562 pairs.

### B.4 S — semantic conflict (model-based) — current focus
Model: `MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7` (multilingual NLI) on GPU.
A 4-example Bangla probe (2 contradictions, 2 non-contradictions) must pass before a run;
it passed 4/4 (P(contradiction) 0.918, 0.938 vs 0.020, 0.002). Clauses are split into
sentences; the top-4 most rule-bearing sentences per clause are kept.

**S v1** — score = MAX contradiction probability over all sentence pairs (≤16) and both
directions (≤32 checks):

| tier | true (≥0.90) | unknown | false (≤0.10) |
|---|---|---|---|
| T1 | 405/2051 | 1643/2051 | 3/2051 |
| T2 | 1005/3888 | 2866/3888 | 17/3888 |
| T3 | 113/623 | 509/623 | 1/623 |

Diagnosis: implausible. T2 (different programmes) flags *more* than T1 (editions of one
programme); "false" almost never occurs. Cause: max over ~32 noisy probabilities is biased
high, and NLI labels sentences about different subjects with different specifics
("programme A pays 500", "programme B pays 800") as contradiction.

**S v2** — a sentence pair is considered only if content-word Jaccard overlap ≥ 0.15
(same subject); score = MIN(contradiction A→B, contradiction B→A), counted only if
contradiction > entailment in both directions; clause score = best such pair; a clause pair
with no same-subject sentence pair → "false" (reason recorded). **Revised after review: a
missing alignment is missing evidence and now maps to "unknown"; "false" only when aligned
text was scored and showed no contradiction.** v2 reason counts: no aligned pair 4,190 (T1 1,337 /
T2 2,301 / T3 552), entailment won 1,516, scored 856.

| tier | true | unknown | false |
|---|---|---|---|
| T1 | 12/2051 | 159/2051 | 1880/2051 |
| T2 | 67/3888 | 463/3888 | 3358/3888 |
| T3 | 2/623 | 16/623 | 605/623 |

Only 10,602 sentence pairs reached the model (~1.6 per clause pair), i.e. the overlap gate
removed most pairs before scoring. Concerns: (a) likely too strict — conflicting sentences
can use different words (paraphrase, "৬৫ বছর" vs "বয়স্ক"); (b) T2 rate (1.7%) still exceeds
T1 (0.6%); (c) mapping "no same-subject sentence" to **false** may violate the spirit of the
three-valued rule (absence of lexical overlap is not proof of no conflict) — open question.
Planned now: v2b with overlap ≥ 0.08 as a sensitivity run, plus a count of verdict reasons.

### B.5 Human labels for S (the blocker)
- A blind sheet of 100 pairs, stratified by tier × v1 score bucket: T1 25/20/15 (high/mid/low),
  T2 10/8/7, T3 6/5/4, seeded. Model scores are kept in a separate key file, not shown.
- Labels: C (conflict) / N (no conflict) / ? (can't tell).
- An evaluation script scores any number of S versions against the same labels:
  three-valued confusion, precision of "true", recall of C, share decided, threshold sweep
  with best F1 — all k/n.
- **Status: not labelled yet. No accuracy number exists for any S version.**
- Caveat recorded in the output: sample is stratified by v1 score, so numbers describe the
  sample, not the 6,562-pair population.

### B.6 T — temporal overlap
Code exists: T is true/false only from verified day-level applicability windows, else unknown;
fiscal-year tokens in titles are audit hints only, never decisions. **No verified windows have
been collected, so T = unknown for every pair**, which makes every final decision unknown or
false today. Plan: collect windows only for documents appearing in S=true/unknown pairs;
derive window ends from U (repeal effective dates) where available.

### B.7 Reference case
Disability allowance: 2013 policy disqualifies a student receiving another allowance from the
stipend; 2025 policy §5 allows the difference. Hand-labelled S=true, T=unknown, U=unknown,
decision=unknown. **The 2025 §5 clause is not in the index (OCR/scan gap), so no pipeline
version can find this case.** It remains a fixture for U (which does work on it).

---

## C. Other workstreams (status only)
- Clause hover tooltip + Bangla/English voice read-out: interface contract written for a
  second developer (Codex); not built. bbox availability confirmed (14,906/14,906).
- Explanations: currently Gemini; migration to local Ollama not started.
- Spelling tolerance: not built; the benchmark's misspelled set will measure it.
- Ministry plug-ins (Home, Land), knowledge-graph contradiction edges, validator, timeline,
  scanned-PDF retrieval: not started.

---

## D. Plan (ordered)
1. Human review of the 300-question sheets → freeze → first retrieval baseline.
2. Label the 100 S pairs → evaluate S v1 / v2 / v2b → pick version and thresholds.
3. If no S version reaches usable precision, add (in this order):
   a. **slot comparison**: extract amount / age / income-limit / deadline from both clauses
      (extractors already exist) and compare values when the slot and programme match —
      most real policy conflicts are numeric, where NLI is weak;
   b. **LLM judge** (local, via Ollama) only for the "unknown" band, with the evidence
      sentences, returning C / N / unknown.
4. Run U over the S-positive pairs; collect T windows for those documents; compute final
   decisions; add contradiction edges to the knowledge graph.
5. Then features: tooltip + voice, Ollama explanations, spelling robustness (re-score the
   benchmark before/after the Unicode fix).

---

## E. Questions for the reviewer
1. Is MIN-over-directions with an entailment check a sound way to aggregate sentence-level NLI
   into a clause-level conflict score? Better alternatives for long, OCR-noisy legal clauses?
2. Should "no same-subject sentence pair" map to **false** or **unknown** under a strict
   three-valued design where missing evidence must not become a verdict?
3. Is lexical Jaccard ≥ 0.15 a reasonable same-subject gate for Bangla, or should it be
   embedding similarity between sentences (bge-m3 is available)?
4. Is a 100-pair, single-labeller set, stratified by v1 score, enough to choose between
   versions and to report precision/recall in a thesis? What size / agreement protocol would
   you require?
5. Is mDeBERTa-v3 (2mil7) a defensible NLI model for Bangla legal text, given that a 4-item
   probe passed? What stronger Bangla-capable options fit on an RTX 3060?
6. For the retrieval benchmark: is LLM-drafted + pooled + human-verified gold acceptable for a
   thesis if the pooling bias is stated? Is 60 answerable per ministry enough?
7. Is it methodologically correct to fix the Unicode normalisation only after the first
   baseline, to report the before/after effect?

---

## F. Where things are (repo paths)
- Contract & decision rule: `src/unmochon_live/pt_nli/contract.py`
- Candidate generation core: `src/unmochon_live/pt_nli/candgen.py`; runner `benchmarks/pipeline/01_candidate_generation.py`
- Consolidate: `benchmarks/pipeline/02_candidate_consolidate.py`; prefilter `02b_prefilter.py`
- S check: `src/unmochon_live/pt_nli/s_check.py`; runner `benchmarks/pipeline/03s_s_check.py`;
  label sheet `03s_label_sheet.py`; evaluation `03s_eval_labels.py`
- T: `benchmarks/pipeline/03_t_check.py`; U: `04_u_detect.py`, `05_u_resolve.py`
- Benchmark: `benchmarks/dataset300/` (SPEC.md, scripts), data in `data/dataset300/`
- Tests: `tests/pt_nli/` (22), `tests/dataset300/` (14)
