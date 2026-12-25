# Unmochon-300: retrieval & routing benchmark (v1)

Purpose: answer "on what basis do you claim the system works?" with a frozen,
human-verified question set and exact metrics (k/n, never bare %).

## Composition (300)

| case_type        | n   | per ministry (SW/AG/DM) | correct system action          |
|------------------|-----|-------------------------|--------------------------------|
| answerable       | 180 | 60 / 60 / 60            | ANSWER with gold evidence      |
| misspelled       | 45  | 15 / 15 / 15            | ANSWER (same gold as its source question) |
| multi_evidence   | 15  | 5 / 5 / 5               | ANSWER; needs >=2 evidence groups (e.g. 2013 vs 2025) |
| verified_missing | 30  | 10 SW-adjacent, 10 AG/DM-adjacent, 10 other ministries | REQUEST_RESEARCH_PERMISSION (government, not indexed) |
| unrelated        | 30  | —                       | DECLINE_OUT_OF_DOMAIN (NOT government at all) |

`misspelled` rows are typo/phonetic/Banglish variants of `answerable` rows
(`variant_of`), so robustness = metric(misspelled) vs metric(their originals) on the
same gold — a paired comparison, not a separate population.

Answer actions accepted: ANSWER_FROM_EVIDENCE or SHOW_SOURCE_VERSIONS.
"unrelated" must be non-government; anything about any government service
(passport, NID, Hajj, land mutation...) is verified_missing -> ask permission, research.

## Split (no leakage)

`document_family` = program_name if present, else the programme code from doc_id
(tokens before the first year, ministry prefix dropped, aliases merged: OldAgeAll=OAA,
DA=DisaAllow=DA_edu, ...), so all editions of one programme share a split. split = heldout if sha256(family) % 3 == 0 else dev (~1/3 heldout).
All questions of one family share a split. Heldout is scored ONCE, at the end.
Tune only on dev.

## Gold construction (why it's defensible)

1. Questions DRAFTED from a sampled clause (drafter: Claude or a human — recorded in
   `drafted_by`). Citizen phrasing; must not copy clause wording. The source clause is
   provenance (`source_clause_id`), NOT automatically gold.
2. POOLING: for each question, union of dense (bge-m3) top-10 + BM25 top-10
   (+ the system's own top-10 when available). Pooling is independent of the drafter.
3. HUMAN REVIEW of every row: question sensible? which pooled clauses actually answer
   it? -> `gold_evidence_ids`, `required_evidence_groups`, `expected_answer`,
   `reviewer_id`, `source_reviewed=true`. Unreviewed rows cannot be frozen.
4. FREEZE: sha256 of the gold file recorded; the scorer refuses a changed gold.

Known limitation to state in the thesis: pooled gold can miss relevant clauses that no
lane retrieved (standard TREC pooling bias); questions are LLM-drafted, human-verified.

## Metrics (reported as k/n)

answerable+multi_evidence: Hit@1, Hit@3, Hit@10, MRR, Complete-evidence@3/@10,
false-decline count, unnecessary-permission count, ministry-mismatch count.
misspelled: same metrics + paired delta vs originals.
verified_missing: permission-requested k/n. unrelated: declined k/n.
Everything per ministry and per split.

## Scope rules

* Only SW / AG / DM. Home Affairs / Land are not in this benchmark.
* Contradiction detection (PT-NLI) has its OWN pair-level benchmark; not mixed here.

## Pipeline (who runs what)

| step | script | where |
|---|---|---|
| 1 sample clauses | export_clause_sample.py | GPU PC (AG/DM); SW done offline from CSV |
| 2 draft questions | drafts/<min>_drafts.py -> assemble_drafts.py | Claude drafts, committed |
| 3 system run on drafts (optional, improves pool fairness) | score.py queries + existing runner | GPU PC |
| 4 pool + review sheet | pool_candidates.py | GPU PC |
| 5 human review | Excel, fill RELEVANT/QUESTION_OK/ANSWER/REVIEWER | team |
| 6 gold | review_to_gold.py | anywhere |
| 7 freeze, export blinded queries, score | score.py freeze / queries / score | anywhere |
| retrieval evaluation (4 systems) | eval_known_item.py | GPU PC |

Never regenerate a committed clause sample: drafts index into it by row number.
