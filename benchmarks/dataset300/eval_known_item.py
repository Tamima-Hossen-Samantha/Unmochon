"""Known-item retrieval evaluation on Unmochon-300 drafts — compare 4 systems.

Gold (automatic, no human review needed):
  strict  = the exact clause the question was written from (source_clause_id)
  doc     = that clause's document (source_doc_id)
Questions whose source clause is not in the index are excluded and counted.
State on the poster: "known-item evaluation: LLM-drafted questions, gold = source clause;
human-verified evaluation in progress". Retrieval is run WITHOUT a ministry filter (realistic).

Systems:  BM25 | Dense (index model) | Hybrid RRF (stage 1) | Unmochon full (= the app's own pipeline, UI/app.py)
Optional extra dense baselines on the SAME clauses (--extra-models), each also fused with BM25 by RRF:
  e.g. intfloat/multilingual-e5-base (uses "query: "/"passage: " prefixes), a BanglaBERT checkpoint.
Metrics: Hit@1/3/5/10 (= Recall@k here: one gold clause per question), MRR@10, nDCG@10, latency.
Precision@k is not reported: with one gold clause it is capped at 1/k and adds nothing over Hit@k.

  python benchmarks/dataset300/eval_known_item.py --out-dir results\\known_item_v1
  python benchmarks/dataset300/eval_known_item.py --out-dir results\\known_item_v2 --extra-models intfloat/multilingual-e5-base
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO))
from common import MINISTRIES, read_jsonl  # noqa: E402

K = (1, 3, 5, 10)
DEPTH = 10
BASE_SYSTEMS = ["BM25", "Dense (bge-m3)", "Hybrid RRF"]
FULL = "Unmochon full"
RERANK = "Hybrid + reranker"
V2 = "Unmochon v2"
# Reranker variants tried, chosen on DEV only (name, candidate pool, document title, digit normalisation).
# The first is the plain reranker reported as "Hybrid + reranker".
VARIANTS = [("plain", "rrf", False, False), ("title", "rrf", True, False),
            ("title+union", "union", True, False), ("title+union+numbers", "union", True, True)]
SYSTEMS = BASE_SYSTEMS + [FULL]  # extended in main() with --extra-models / --ablation
# Ablations of the app's pipeline: (name, top_docs, hard ministry filter, out-of-scope gate)
ABLATIONS = [("App: 8 docs", 8, True, True), ("App: no ministry filter", 3, False, True),
             ("App: no OOS gate", 3, True, False), ("App: 8 docs, no filter", 8, False, True)]


def wilson(k: int, n: int, z: float = 1.96):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (round(max(0, c - h), 3), round(min(1, c + h), 3))


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value for discordant counts b, c."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    p = sum(math.comb(n, i) for i in range(0, k + 1)) / 2 ** n
    return round(min(1.0, 2 * p), 4)


def first_rank(ids, gold):
    return next((i for i, x in enumerate(ids, 1) if x in gold), None)


class ExtraDense:
    """Another embedding model over exactly the indexed clauses (same corpus as every system).
    Brute-force cosine in numpy: 15k x 768 floats fits in memory; no FAISS needed for this size."""

    def __init__(self, name, collection, cache_dir: Path, batch=64):
        import numpy as np
        from sentence_transformers import SentenceTransformer
        self.np, self.name = np, name
        self.e5 = "e5" in name.lower()
        self.model = SentenceTransformer(name)
        ids, docs, off = [], [], 0
        while True:
            g = collection.get(include=["documents"], limit=2000, offset=off)
            if not g["ids"]:
                break
            ids += g["ids"]
            docs += [d or "" for d in g["documents"]]
            off += len(g["ids"])
        self.ids = ids
        cache_dir.mkdir(parents=True, exist_ok=True)
        f = cache_dir / (re.sub(r"[^A-Za-z0-9]+", "_", name) + f"_{len(ids)}.npy")
        if f.exists():
            self.mat = np.load(f)
        else:
            print(f"encoding {len(ids)} clauses with {name} (one-time) ...", flush=True)
            pre = "passage: " if self.e5 else ""
            self.mat = self.model.encode([pre + d for d in docs], batch_size=batch, normalize_embeddings=True,
                                         show_progress_bar=True).astype("float32")
            np.save(f, self.mat)

    def search(self, query, k):
        q = self.model.encode([("query: " if self.e5 else "") + query], normalize_embeddings=True)[0]
        sc = self.mat @ q
        top = self.np.argpartition(-sc, min(k, len(sc) - 1))[:k]
        return [self.ids[i] for i in sorted(top, key=lambda i: -sc[i])]


def score_rows(rows, runs):
    """rows: list of question dicts; runs: {system: {qid: (clause_ids, doc_ids)}}"""
    out = {}
    for s in runs:
        n = len(rows)
        st = {f"strict_hit@{k}": 0 for k in K} | {f"doc_hit@{k}": 0 for k in K}
        rr = nd = rr5 = 0.0
        per_q = []
        for q in rows:
            cids, dids = runs[s][q["query_id"]]
            r = first_rank(cids[:DEPTH], {q["source_clause_id"]})
            rd = first_rank(dids[:DEPTH], {q["source_doc_id"]})
            for k in K:
                st[f"strict_hit@{k}"] += bool(r and r <= k)
                st[f"doc_hit@{k}"] += bool(rd and rd <= k)
            rr += 1 / r if r else 0
            rr5 += 1 / r if r and r <= 5 else 0
            nd += 1 / math.log2(r + 1) if r else 0  # one relevant clause: ideal DCG = 1
            per_q.append((q.get("document_family") or q["query_id"], (1 / r if r and r <= 5 else 0)))
        out[s] = {"n": n, **{m: {"k": v, "rate": round(v / n, 3) if n else 0, "ci95": wilson(v, n)}
                             for m, v in st.items()},
                  "MRR@5": round(rr5 / n, 3) if n else 0, "MRR@5_ci95_bootstrap": bootstrap_ci(per_q),
                  "MRR@10": round(rr / n, 3) if n else 0, "nDCG@10": round(nd / n, 3) if n else 0}
    return out


def app_variant(app, text, top_docs, use_ministry, gate):
    """The app's search_question steps (UI/app.py) with one setting changed."""
    import scripts.retrieval.two_stage as ts
    q = app.translator.to_bengali(text)
    intents = app.detect_intents(q)
    ministry = app._infer_ministry(q) if use_ministry else None
    original_gate = ts._is_out_of_scope
    if not gate:
        ts._is_out_of_scope = lambda *x: False
    try:
        res = ts.two_stage_search(app.retriever, q, intents, app.EXTRACTORS_FOR_INTENT, ministry=ministry,
                                  stage1_k=100, top_docs=top_docs, return_k=DEPTH)
    finally:
        ts._is_out_of_scope = original_gate
    return [r["id"] for r in res if r.get("id") and r.get("id") != "out_of_scope"]


def bootstrap_ci(per_q, reps=2000, seed=7):
    """95% percentile bootstrap of a mean, resampling whole programme families (questions about the
    same programme are not independent), not single questions."""
    import random
    fam = {}
    for f, v in per_q:
        fam.setdefault(f, []).append(v)
    groups = list(fam.values())
    if len(groups) < 2:
        return None
    rnd, means = random.Random(seed), []
    for _ in range(reps):
        pick = [g for _ in groups for g in [rnd.choice(groups)]]
        vals = [v for g in pick for v in g]
        means.append(sum(vals) / len(vals))
    means.sort()
    return [round(means[int(0.025 * reps)], 3), round(means[int(0.975 * reps) - 1], 3)]


def hits_vector(rows, run, k=5):
    return [bool((r := first_rank(run[q["query_id"]][0][:k], {q["source_clause_id"]})) and r <= k) for q in rows]


def write_judge_sheet(out: Path, collection, questions, systems: dict, k: int = 3, seed: int = 7):
    """Blind sheet for human judges: each system's top k clauses per question, pooled, de-duplicated
    and shuffled, without system names or ranks. The key (which system ranked what) is written separately.
    Judges fill GRADE: 2 = answers the question, 1 = useful but incomplete, 0 = does not answer."""
    import csv
    import random
    rnd = random.Random(seed)
    rows, key = [], {}
    for q in questions:
        ids = list(dict.fromkeys(c for s in systems.values() for c in s.get(q["query_id"], [])[:k]))
        if not ids:
            continue
        g = collection.get(ids=ids, include=["documents", "metadatas"])
        info = {i: (t, m or {}) for i, t, m in zip(g["ids"], g["documents"], g["metadatas"])}
        rnd.shuffle(ids)
        for cid in ids:
            item = f"J{len(rows) + 1:04d}"
            key[item] = {"query_id": q["query_id"], "clause_id": cid,
                         "ranks": {s: run.get(q["query_id"], [])[:k].index(cid) + 1
                                   for s, run in systems.items() if cid in run.get(q["query_id"], [])[:k]}}
            t, m = info.get(cid, ("", {}))
            rows.append({"ITEM": item, "QUESTION": q["question"], "DOCUMENT": m.get("doc_id", ""),
                         "PAGE": m.get("page_number", ""), "CLAUSE": t, "GRADE (2/1/0)": "", "NOTE": ""})
    with open(out / "judge_sheet.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["ITEM"])
        w.writeheader()
        w.writerows(rows)
    (out / "judge_key.json").write_text(json.dumps({"k": k, "systems": list(systems), "items": key},
                                                   ensure_ascii=False, indent=1), encoding="utf-8")


def make_charts(report, out: Path):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as e:  # noqa: BLE001
        print(f"  charts skipped (matplotlib missing: {e}); pip install matplotlib")
        return
    palette = ["#9aa5b1", "#5b8def", "#2e9d8f", "#d9822b", "#8e6bbf", "#c4566b", "#6b8e23", "#b8860b"]
    colors = [palette[i % len(palette)] for i in range(len(SYSTEMS))]
    w = 0.8 / len(SYSTEMS)
    off = lambda i: (i - (len(SYSTEMS) - 1) / 2) * w
    ov = report["answerable_all"]
    # 1. overall metrics by system
    metrics = ["strict_hit@1", "strict_hit@5", "strict_hit@10", "MRR@10", "nDCG@10"]
    fig, ax = plt.subplots(figsize=(10, 5.6), dpi=200)
    for i, s in enumerate(SYSTEMS):
        vals = [ov[s][m] if m in ("MRR@10", "nDCG@10") else ov[s][m]["rate"] for m in metrics]
        bars = ax.bar([x + off(i) for x in range(len(metrics))], vals, w, label=s, color=colors[i])
        for b, v in zip(bars, vals):
            ax.text(b.get_x() + b.get_width() / 2, v + 0.01, f"{v:.2f}", ha="center", fontsize=7)
    ax.set_xticks(range(len(metrics)))
    ax.set_xticklabels(["Hit@1", "Hit@5", "Hit@10", "MRR@10", "nDCG@10"])
    ax.set_ylim(0, 1.05)
    ax.set_ylabel("score")
    ax.set_title(f"Clause retrieval, known-item (n={ov[SYSTEMS[0]]['n']} questions)")
    ax.legend(fontsize=8, ncol=3, loc="upper center", bbox_to_anchor=(0.5, -0.14), frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(out / "fig1_systems_overall.png")
    plt.close(fig)
    # 2. per ministry strict hit@5
    fig, ax = plt.subplots(figsize=(8, 4.5), dpi=200)
    mins = [m for m in MINISTRIES if m in report["answerable_by_ministry"]]
    for i, s in enumerate(SYSTEMS):
        vals = [report["answerable_by_ministry"][m][s]["strict_hit@5"]["rate"] for m in mins]
        bars = ax.bar([x + off(i) for x in range(len(mins))], vals, w, label=s, color=colors[i])
        for b, v in zip(bars, vals):
            ax.text(b.get_x() + b.get_width() / 2, v + 0.01, f"{v:.2f}", ha="center", fontsize=7)
    ax.set_xticks(range(len(mins)))
    ax.set_xticklabels([f"{m}\n(n={report['answerable_by_ministry'][m][SYSTEMS[0]]['n']})" for m in mins])
    ax.set_ylim(0, 1.05)
    ax.set_ylabel("Strict Hit@5")
    ax.set_title("Strict Hit@5 by ministry")
    ax.legend(fontsize=8, ncol=3, loc="upper center", bbox_to_anchor=(0.5, -0.14), frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(out / "fig2_by_ministry.png")
    plt.close(fig)
    # 3. typo robustness
    rb = report["misspelled_paired"]
    fig, ax = plt.subplots(figsize=(8, 4.5), dpi=200)
    w2 = 0.35
    orig = [rb[s]["original_strict_hit@5"]["rate"] for s in SYSTEMS]
    typo = [rb[s]["misspelled_strict_hit@5"]["rate"] for s in SYSTEMS]
    b1 = ax.bar([x - w2 / 2 for x in range(len(SYSTEMS))], orig, w2, label="correct spelling", color="#5b8def")
    b2 = ax.bar([x + w2 / 2 for x in range(len(SYSTEMS))], typo, w2, label="misspelled / Banglish", color="#d9822b")
    for bars, vals in ((b1, orig), (b2, typo)):
        for b, v in zip(bars, vals):
            ax.text(b.get_x() + b.get_width() / 2, v + 0.01, f"{v:.2f}", ha="center", fontsize=7)
    ax.set_xticks(range(len(SYSTEMS)))
    ax.set_xticklabels(SYSTEMS, fontsize=7, rotation=15)
    ax.set_ylim(0, 1.05)
    ax.set_ylabel("Strict Hit@5")
    ax.set_title(f"Spelling robustness (paired, n={rb[SYSTEMS[0]]['pairs']} question pairs)")
    ax.legend(fontsize=8)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(out / "fig3_typo_robustness.png")
    plt.close(fig)
    print(f"  charts -> {out}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--limit", type=int, default=0, help="debug: first N questions")
    ap.add_argument("--extra-models", nargs="*", default=[],
                    help="extra dense baselines (HF ids) encoded over the same indexed clauses")
    ap.add_argument("--emb-cache", default="", help="where to cache extra-model clause embeddings")
    ap.add_argument("--rerank", default="",
                    help="cross-encoder model (e.g. BAAI/bge-reranker-v2-m3): adds 'Hybrid + reranker' and "
                         "'Unmochon v2' (reranker variant + confidence threshold, both chosen on the dev split only)")
    ap.add_argument("--fresh", default="",
                    help="text file, one new human-written question per line: added to the blind judging sheet")
    ap.add_argument("--write-config", action="store_true",
                    help="save the dev-chosen reranker settings to config/reranker.json (the app reads it)")
    ap.add_argument("--banglish", action="store_true",
                    help="reranker systems first rewrite Banglish questions in Bangla (the app's Ollama step)")
    ap.add_argument("--skip-app", action="store_true",
                    help="baselines and --extra-models only: the app is not loaded (one index connection, less memory)")
    ap.add_argument("--ablation", action="store_true",
                    help="also score variants of the app's pipeline (documents kept, ministry filter, OOS gate)")
    a = ap.parse_args()
    if a.skip_app and (a.ablation or a.rerank):
        ap.error("--skip-app cannot be combined with --ablation or --rerank")
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)

    from dotenv import load_dotenv
    load_dotenv(REPO / ".env")
    from unmochon_live.retrieval.hybrid import HybridRetriever
    from unmochon_live.retrieval.query_expansion import expand

    rows = []
    for m in ("SW", "AG", "DM"):
        rows += read_jsonl(REPO / "data" / "dataset300" / f"questions_draft_{m}.jsonl")
    if a.limit:
        rows = rows[: a.limit]
    print("loading retriever ...", flush=True)
    r = HybridRetriever()
    # "Unmochon full" = exactly what the app serves: UI/app.py search_question (translation, intent,
    # ministry inference, its two-stage search) + the app's OCR-garbage filter, explanations off.
    from unmochon_live.config import Settings
    from unmochon_live.original import OriginalBackend
    app_backend = None if a.skip_app else OriginalBackend(Settings.load())
    if app_backend:
        app_backend.original.build_plain_explanation = lambda *x, **k: None
    # Name the dense baseline after the model the index was actually built with (from .env).
    from unmochon_live.retrieval import config as rcfg
    dense_name = f"Dense ({Path(str(rcfg.EMBED_MODEL)).name})"
    print(f"index: {rcfg.CHROMADB_DIR} | embedding model: {rcfg.EMBED_MODEL}", flush=True)
    indexed = set(r.collection.get(ids=sorted({q["source_clause_id"] for q in rows if q.get("source_clause_id")}),
                                   include=[])["ids"])
    meta = {}
    ids_all = sorted(indexed)
    if ids_all:
        g = r.collection.get(ids=ids_all, include=["metadatas"])
        meta = {i: (m or {}) for i, m in zip(g["ids"], g["metadatas"])}

    def doc_of(cids):
        got = r.collection.get(ids=list(cids), include=["metadatas"]) if cids else {"ids": [], "metadatas": []}
        dm = {i: (m or {}).get("doc_id", "") for i, m in zip(got["ids"], got["metadatas"])}
        return [dm.get(c, "") for c in cids]

    extra = []
    for name in a.extra_models:
        dm = ExtraDense(name, r.collection, Path(a.emb_cache) if a.emb_cache else out / "emb_cache")
        short = name.split("/")[-1]
        extra.append((f"Dense ({short})", f"BM25 + {short} RRF", dm))
    SYSTEMS[:] = BASE_SYSTEMS + [x for e in extra for x in e[:2]] + ([] if a.skip_app else [FULL]) + \
        ([v[0] for v in ABLATIONS] if a.ablation else []) + ([RERANK] if a.rerank else [])
    if a.rerank:
        from unmochon_live import rerank as rr
        from unmochon_live.text import banglish_to_bangla
        print(f"loading reranker {a.rerank} ...", flush=True)
        cross = rr.load_cross(a.rerank)
    var_rank = {v[0]: {} for v in VARIANTS}  # variant -> query_id -> ranked ids
    var_top = {v[0]: {} for v in VARIANTS}   # variant -> query_id -> best reranker score
    var_lat = {v[0]: [] for v in VARIANTS}
    SYSTEMS[1] = dense_name

    eval_rows = [q for q in rows if q["case_type"] in ("answerable", "misspelled") and q.get("source_clause_id")]
    excluded = [q["query_id"] for q in eval_rows if q["source_clause_id"] not in indexed]
    eval_rows = [q for q in eval_rows if q["source_clause_id"] in indexed]
    for q in eval_rows:  # doc gold from the index itself (exact doc_id string)
        q["source_doc_id"] = meta[q["source_clause_id"]].get("doc_id", q.get("source_doc_id"))
    oos_rows = [q for q in rows if q["case_type"] == "unrelated"]
    print(f"questions: {len(eval_rows)} evaluable (excluded, source not indexed: {len(excluded)}); "
          f"{len(oos_rows)} out-of-scope", flush=True)

    runs = {s: {} for s in SYSTEMS}
    preds = {s: [] for s in SYSTEMS}
    lat = {s: [] for s in SYSTEMS}  # every question, for review-sheet pooling and later scoring
    oos_declined = 0
    gaps_n = gaps_not_confident = 0
    audit = []  # citation audit candidates: the app's top clause is the gold clause
    t0 = time.time()
    other_rows = [q for q in rows if q["case_type"] in ("multi_evidence", "verified_missing")
                  or (q["case_type"] in ("answerable", "misspelled") and q.get("source_clause_id") not in indexed)]
    fresh_rows = []
    if a.fresh:  # new questions written by people; no gold clause, judged by people (judge_sheet.csv)
        lines = [x.strip() for x in Path(a.fresh).read_text(encoding="utf-8-sig").splitlines() if x.strip()]
        fresh_rows = [{"query_id": f"FRESH_{i:03d}", "question": x, "case_type": "fresh", "split": "fresh",
                       "ministry": ""} for i, x in enumerate(lines, 1)]
    all_rows = eval_rows + oos_rows + other_rows + fresh_rows
    for i, q in enumerate(all_rows, 1):
        text = q["question"]
        ex = expand(text)
        got = {}
        t = time.perf_counter(); bm = r._sparse(ex, DEPTH, allowed_ids=None)[:DEPTH]; lat["BM25"].append(time.perf_counter() - t)
        t = time.perf_counter(); de = r._dense(ex, DEPTH, where=None)[:DEPTH]; lat[dense_name].append(time.perf_counter() - t)
        t = time.perf_counter(); hy = [h["id"] for h in r.search(text, top_k=DEPTH)]; lat["Hybrid RRF"].append(time.perf_counter() - t)
        got.update({"BM25": bm, dense_name: de, "Hybrid RRF": hy})
        for dname, hname, dm in extra:
            t = time.perf_counter(); dx = dm.search(ex, DEPTH); lat[dname].append(time.perf_counter() - t)
            bm50 = r._sparse(ex, 50, allowed_ids=None)
            t = time.perf_counter(); fx = [i for i, _ in r._rrf([dm.search(ex, 50), bm50], 60)][:DEPTH]
            lat[hname].append(time.perf_counter() - t + lat["BM25"][-1])
            got.update({dname: dx, hname: fx})
        if app_backend:
            t = time.perf_counter()
            served = app_backend._search(text, DEPTH)
            lat[FULL].append(time.perf_counter() - t)
            fu = [e.id for e in served.evidence]
            got[FULL] = fu
        else:
            served, fu = None, []
        declined = not fu  # the app shows nothing = it declined the question
        if a.ablation:
            for name, top_docs, use_ministry, gate in ABLATIONS:
                t = time.perf_counter()
                got[name] = app_variant(app_backend.original, text, top_docs, use_ministry, gate)
                lat[name].append(time.perf_counter() - t)
        if a.rerank:
            # second stage: a cross-encoder reads (question, clause) pairs; every variant is scored here
            t = time.perf_counter()
            rq = banglish_to_bangla(text) if a.banglish else text
            union = rr.candidates(r, rq, "union")
            t_cand = time.perf_counter() - t
            done, took = {}, {}
            for name, pool, title, nums in VARIANTS:
                cands = union if pool == "union" else [c for c in union if not c.get("dense_only")]
                key = (pool, title, nums)
                if key not in done:
                    t1 = time.perf_counter()
                    done[key] = rr.score(cross, rq, cands, title, nums)
                    took[key] = time.perf_counter() - t1
                order = sorted(range(len(cands)), key=lambda j: -done[key][j])
                var_rank[name][q["query_id"]] = [cands[j]["id"] for j in order][:DEPTH]
                var_top[name][q["query_id"]] = done[key][order[0]] if cands else float("-inf")
                var_lat[name].append(t_cand + took[key])
            got[RERANK] = var_rank[VARIANTS[0][0]][q["query_id"]]
            lat[RERANK].append(var_lat[VARIANTS[0][0]][-1])
        if q["case_type"] == "answerable" and fu and fu[0] == q.get("source_clause_id"):
            e = served.evidence[0]
            audit.append({"query_id": q["query_id"], "ministry": q["ministry"], "question": q["question"],
                          "clause_id": e.id, "document": e.document_id, "page": e.page,
                          "PDF_OPENS_CORRECT_PAGE (Y/N)": "", "HIGHLIGHT_ON_ANSWER (Y/P/N)": "",
                          "PDF_TYPE (text/scanned)": "", "NOTE": ""})
        for s_ in SYSTEMS:
            act = "DECLINE_OUT_OF_DOMAIN" if (s_ == FULL and declined) else "ANSWER_FROM_EVIDENCE"
            preds[s_].append({"query_id": q["query_id"], "ranked_ids": got[s_], "action": act, "run": s_})
        if q["case_type"] == "unrelated":
            oos_declined += declined
            continue
        if q["case_type"] == "verified_missing":
            gaps_n += 1
            gaps_not_confident += bool(served) and not served.sufficient
            continue
        if q not in eval_rows:
            continue
        for s in SYSTEMS:
            runs[s][q["query_id"]] = (got[s], doc_of(got[s]))
        if i % 25 == 0:
            print(f"  {i}/{len(all_rows)}  ({time.time() - t0:.0f}s)", flush=True)

    v2_info = None
    if a.rerank:
        # 1. choose the variant on DEV answerable questions only (MRR@10; ties -> the simpler one)
        dev_q = [q for q in eval_rows if q["case_type"] == "answerable" and q["split"] == "dev"]
        def dev_scores(name):
            rk = [first_rank(var_rank[name][q["query_id"]], {q["source_clause_id"]}) for q in dev_q]
            n = max(1, len(rk))
            return {"hit@1": round(sum(x == 1 for x in rk) / n, 3), "hit@5": round(sum(bool(x and x <= 5) for x in rk) / n, 3),
                    "MRR@10": round(sum(1 / x for x in rk if x) / n, 4)}
        dev_table = {v[0]: dev_scores(v[0]) for v in VARIANTS}
        chosen = max(VARIANTS, key=lambda v: (dev_table[v[0]]["MRR@10"], -VARIANTS.index(v)))
        top = var_top[chosen[0]]
        # 2. confidence threshold on DEV only: keep answerable questions vs flag questions our PDFs cannot
        #    answer (unrelated + on-topic-but-missing), balanced
        gaps = [q for q in rows if q["case_type"] == "verified_missing"]
        dev_ans = [top[q["query_id"]] for q in dev_q]
        dev_neg = [top[q["query_id"]] for q in oos_rows + gaps if q["split"] == "dev" and q["query_id"] in top]
        def balanced(th):
            return (sum(x >= th for x in dev_ans) / max(1, len(dev_ans)) + sum(x < th for x in dev_neg) / max(1, len(dev_neg))) / 2
        threshold = max(sorted(set(dev_ans + dev_neg)), key=balanced) if dev_ans and dev_neg else float("-inf")
        # 3. Unmochon v2 always shows its clauses; below the threshold they come with a "could not verify" warning
        SYSTEMS.append(V2)
        runs[V2], lat[V2], preds[V2] = {}, var_lat[chosen[0]], []
        for q in eval_rows:
            ids = var_rank[chosen[0]][q["query_id"]]
            runs[V2][q["query_id"]] = (ids, doc_of(ids))
            preds[V2].append({"query_id": q["query_id"], "ranked_ids": ids, "run": V2, "confident": top[q["query_id"]] >= threshold,
                              "action": "ANSWER_FROM_EVIDENCE" if top[q["query_id"]] >= threshold else "SHOW_WITH_WARNING"})
        def flagged(qs, sp):
            sel = [q for q in qs if q["split"] == sp and q["query_id"] in top]
            return f'{sum(top[q["query_id"]] < threshold for q in sel)}/{len(sel)}'
        def confident_correct(sp):
            sel = [q for q in eval_rows if q["case_type"] == "answerable" and q["split"] == sp and top[q["query_id"]] >= threshold]
            return f'{sum(var_rank[chosen[0]][q["query_id"]][:1] == [q["source_clause_id"]] for q in sel)}/{len(sel)}'
        cfg = {"model": a.rerank, "pool": chosen[1], "title": chosen[2], "numbers": chosen[3],
               "threshold": round(threshold, 4), "enabled": True}
        v2_info = {"chosen_variant": chosen[0], "chosen_on": "dev split only (MRR@10)", "dev_variants": dev_table,
                   "threshold": cfg["threshold"], "threshold_chosen_on": "dev: answerable vs unrelated + not-in-our-PDFs",
                   "dev_balanced_accuracy": round(balanced(threshold), 3),
                   "flagged_not_confident": {sp: {"answerable (should be low)": flagged([q for q in eval_rows if q["case_type"] == "answerable"], sp),
                                                  "unrelated (should be high)": flagged(oos_rows, sp),
                                                  "not in our PDFs (should be high)": flagged(gaps, sp)}
                                             for sp in ("dev", "heldout")},
                   "confident_and_rank1_correct": {sp: confident_correct(sp) for sp in ("dev", "heldout")},
                   "config": cfg, "banglish_rewrite": a.banglish}
        (out / "reranker_config.json").write_text(json.dumps(cfg, indent=1), encoding="utf-8")
        write_judge_sheet(out, r.collection, [q for q in eval_rows if q["case_type"] == "answerable" and q["split"] == "heldout"]
                          + fresh_rows, {V2: var_rank[chosen[0]],
                                         dense_name: {p_["query_id"]: p_["ranked_ids"] for p_ in preds[dense_name]}})
        if a.write_config:
            (REPO / "config" / "reranker.json").write_text(json.dumps(cfg, indent=1), encoding="utf-8")
            print(f"app reranker settings -> {REPO / 'config' / 'reranker.json'}", flush=True)

    ans = [q for q in eval_rows if q["case_type"] == "answerable"]
    mis = [q for q in eval_rows if q["case_type"] == "misspelled"]
    by_id = {q["query_id"]: q for q in eval_rows}
    app_rr = getattr(app_backend.original, "reranker", None) if app_backend else None
    report = {
        "app_pipeline": "not run (--skip-app)" if not app_backend else
                        ("reranker " + json.dumps(app_rr.cfg)) if app_rr else "old two-stage search (no config/reranker.json)",
        "method": "known-item: LLM-drafted questions, gold = source clause (strict) / its document (doc). "
                  "No ministry filter. Human-verified evaluation in progress.",
        "counts": {"answerable_evaluated": len(ans), "misspelled_evaluated": len(mis),
                   "excluded_source_not_indexed": len(excluded), "excluded_ids": excluded,
                   "out_of_scope": len(oos_rows)},
        "answerable_all": score_rows(ans, runs),
        "answerable_by_ministry": {m: score_rows([q for q in ans if q["ministry"] == m], runs)
                                   for m in MINISTRIES if any(q["ministry"] == m for q in ans)},
        "answerable_by_split": {sp: score_rows([q for q in ans if q["split"] == sp], runs)
                                for sp in ("dev", "heldout")},
    }
    # paired typo robustness: misspelled rows whose original is also evaluable
    pairs = [(q, by_id[q["variant_of"]]) for q in mis if q["variant_of"] in by_id]
    rb = {}
    for s in SYSTEMS:
        o = hits_vector([p[1] for p in pairs], runs[s])
        t = hits_vector([p[0] for p in pairs], runs[s])
        n = len(pairs)
        rb[s] = {"pairs": n,
                 "original_strict_hit@5": {"k": sum(o), "rate": round(sum(o) / n, 3) if n else 0},
                 "misspelled_strict_hit@5": {"k": sum(t), "rate": round(sum(t) / n, 3) if n else 0},
                 "lost_by_typo": sum(1 for x, y in zip(o, t) if x and not y),
                 "gained_by_typo": sum(1 for x, y in zip(o, t) if y and not x)}
    report["misspelled_paired"] = rb
    # significance: Unmochon full vs each baseline, Strict Hit@5, exact McNemar (paired)
    main = V2 if a.rerank else FULL if app_backend else "Hybrid RRF"  # the system each baseline is compared with
    full_v = hits_vector(ans, runs[main])
    report["significance_vs_full_hit@5"] = {"compared_system": main}
    for s in [x for x in SYSTEMS if x != main]:
        base = hits_vector(ans, runs[s])
        b = sum(1 for f, x in zip(full_v, base) if f and not x)
        c = sum(1 for f, x in zip(full_v, base) if x and not f)
        report["significance_vs_full_hit@5"][s] = {"full_wins": b, "baseline_wins": c,
                                                   "mcnemar_p": mcnemar_exact(b, c)}
    if not app_backend:  # the app was not run: no out-of-scope or coverage numbers
        oos_rows, gaps_n = [], 0
    report["out_of_scope_declined_by_full_system"] = {"k": oos_declined, "n": len(oos_rows),
                                                      "rate": round(oos_declined / len(oos_rows), 3) if oos_rows else 0}
    report["coverage_gaps_not_answered_confidently"] = {"k": gaps_not_confident, "n": gaps_n,
        "note": "verified-missing questions where the app did not claim a sufficient answer (it then offers the official-web search)"}
    # 25 citation-audit links, spread over ministries, for a manual check in the running app
    import csv as _csv
    import random as _random
    _random.Random(11).shuffle(audit)
    picked = []
    for m in MINISTRIES:
        picked += [a for a in audit if a["ministry"] == m][:9]
    if picked:
        with open(out / "citation_audit_sheet.csv", "w", encoding="utf-8-sig", newline="") as f:
            w = _csv.DictWriter(f, fieldnames=list(picked[0]))
            w.writeheader()
            w.writerows(picked[:25])
    def lat_stats(v):
        v = sorted(v)
        return {"median_ms": round(1000 * v[len(v) // 2], 1), "p95_ms": round(1000 * v[int(0.95 * (len(v) - 1))], 1)} if v else {}
    report["latency_per_query"] = {s: lat_stats(lat[s]) for s in SYSTEMS}
    report["systems"] = SYSTEMS
    if v2_info:
        report["unmochon_v2"] = v2_info
    report["index"] = {"chromadb_dir": str(rcfg.CHROMADB_DIR), "embedding_model": str(rcfg.EMBED_MODEL)}
    slug = {s: re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_") for s in SYSTEMS}
    slug.update({"BM25": "bm25", dense_name: "dense", "Hybrid RRF": "hybrid", FULL: "full"})
    for s_, rows_ in preds.items():
        with open(out / f"predictions_{slug[s_]}.jsonl", "w", encoding="utf-8") as f:
            for r_ in rows_:
                f.write(json.dumps(r_, ensure_ascii=False) + "\n")
    (out / "known_item_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    # flat table for the poster
    def table(scores):
        lines = ["system,n,hit@1,hit@3,hit@5,hit@10,hit@5_ci95,MRR@5,MRR@5_ci95,MRR@10,nDCG@10,doc_hit@1,doc_hit@5,median_ms"]
        for s in SYSTEMS:
            x = scores[s]
            ci = x["strict_hit@5"]["ci95"]
            lines.append(",".join([s, str(x["n"])] + [f'{x[m]["rate"]:.3f}' for m in
                         ("strict_hit@1", "strict_hit@3", "strict_hit@5", "strict_hit@10")] + [f"{ci[0]:.3f}-{ci[1]:.3f}"] +
                         [f'{x["MRR@5"]:.3f}', "-".join(f"{v:.3f}" for v in (x["MRR@5_ci95_bootstrap"] or [])) or "n/a",
                          f'{x["MRR@10"]:.3f}', f'{x["nDCG@10"]:.3f}'] +
                         [f'{x[m]["rate"]:.3f}' for m in ("doc_hit@1", "doc_hit@5")] +
                         [str(report["latency_per_query"][s].get("median_ms", ""))]))
        return lines
    lines = table(report["answerable_all"])
    (out / "table_systems.csv").write_text("\n".join(lines), encoding="utf-8")
    # the numbers to report: held-out questions were never used to choose any setting
    (out / "table_heldout.csv").write_text("\n".join(table(report["answerable_by_split"]["heldout"])), encoding="utf-8")
    print("HELD-OUT (report these):\n" + "\n".join(table(report["answerable_by_split"]["heldout"])))
    print("ALL:\n" + "\n".join(lines))
    print(json.dumps({"unmochon_v2": report.get("unmochon_v2"), "typo": rb, "significance": report["significance_vs_full_hit@5"],
                      "oos": report["out_of_scope_declined_by_full_system"],
                      "counts": {k: v for k, v in report["counts"].items() if k != "excluded_ids"}}, indent=1))
    make_charts(report, out)


if __name__ == "__main__":
    main()
