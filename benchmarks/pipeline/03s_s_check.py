"""B3s — S (semantic conflict) check on prefiltered tier files. GPU if available.

  python benchmarks/pipeline/03s_s_check.py --in-dir C:\\unmochon_cache\\candidates\\tiers \
         --out-dir C:\\unmochon_cache\\candidates\\scored

Writes, per tier:  scored_T1.jsonl (ComparisonRecords with s_* filled, decision
re-derived), s_evidence_T1.jsonl (best sentence pair per direction), and
s_stats.json. Runs a Bangla probe first and STOPS if the model fails it
(override with --skip-probe-check only after reporting the failure).
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src"))
from unmochon_live.pt_nli import s_check  # noqa: E402
from unmochon_live.pt_nli.contract import _normalize_record, load_records  # noqa: E402

DEFAULT_MODEL = "MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7"


def make_scorer(model_name: str, batch: int, max_len: int):
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    tok = AutoTokenizer.from_pretrained(model_name)
    mdl = AutoModelForSequenceClassification.from_pretrained(model_name).to(dev).eval()
    if dev == "cuda":
        mdl = mdl.half()
    labels = {v.lower(): int(k) for k, v in mdl.config.id2label.items()}
    ci = next((i for name, i in labels.items() if name.startswith("contradict")), None)
    ei = next((i for name, i in labels.items() if name.startswith("entail")), None)
    if ci is None or ei is None:
        raise SystemExit(f"model needs 'contradiction' and 'entailment' labels: {mdl.config.id2label}")
    stats = {"truncated": 0, "pairs": 0}

    @torch.inference_mode()
    def scorer3(prem, hyp):
        out = []
        for i in range(0, len(prem), batch):
            enc = tok(list(prem[i:i + batch]), list(hyp[i:i + batch]), truncation=True,
                      max_length=max_len, padding=True, return_tensors="pt",
                      return_overflowing_tokens=False)
            stats["truncated"] += int((enc["attention_mask"].sum(1) >= max_len).sum())
            stats["pairs"] += enc["input_ids"].shape[0]
            logits = mdl(**{k: v.to(dev) for k, v in enc.items()}).logits.float()
            pr = torch.softmax(logits, -1)
            out.extend(zip(pr[:, ci].tolist(), pr[:, ei].tolist()))
        return out

    def scorer(prem, hyp):
        return [c for c, _ in scorer3(prem, hyp)]
    return scorer, scorer3, dev, stats


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--in-dir", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--tiers", default="T1,T2,T3")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--k-sentences", type=int, default=4)
    ap.add_argument("--lo", type=float, default=0.10)
    ap.add_argument("--hi", type=float, default=0.90)
    ap.add_argument("--batch", type=int, default=64)
    ap.add_argument("--max-len", type=int, default=256)
    ap.add_argument("--limit", type=int, default=0, help="debug: first N pairs per tier")
    ap.add_argument("--skip-probe-check", action="store_true")
    ap.add_argument("--mode", choices=["v1", "v2"], default="v2",
                    help="v1 = max over sentence pairs/directions (biased high); v2 = same-subject, both directions")
    ap.add_argument("--min-overlap", type=float, default=0.15, help="v2 same-subject word overlap")
    ap.add_argument("--ent-hi", type=float, default=0.80,
                    help="v2: S=false needs an aligned pair with P(entailment) >= this and low contradiction")
    a = ap.parse_args()

    scorer, scorer3, dev, tstats = make_scorer(a.model, a.batch, a.max_len)
    print(f"model {a.model} on {dev}  mode={a.mode}", flush=True)
    ok, rows = s_check.probe_ok(scorer)
    for exp, p, good in rows:
        print(f"  probe expected={exp:<13} P(contradiction)={p:.3f}  {'OK' if good else 'WRONG'}", flush=True)
    if not ok and not a.skip_probe_check:
        raise SystemExit("Bangla probe FAILED: this model does not handle Bangla NLI well enough. "
                         "Send this output; do not run the full job with it.")

    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stats = {"model": a.model, "device": dev, "params": {k: v for k, v in vars(a).items()
                                                          if k not in ("in_dir", "out_dir")},
             "probe": [{"expected": e, "p": round(p, 4), "ok": g} for e, p, g in rows], "tiers": {}}
    for t in a.tiers.split(","):
        src = Path(a.in_dir) / f"pairs_{t}.jsonl"
        if not src.exists():
            print(f"skip {t}: {src} not found")
            continue
        recs = load_records(str(src))
        if a.limit:
            recs = recs[:a.limit]
        t0, dist, reasons = time.time(), collections.Counter(), collections.Counter()
        hist = collections.Counter()
        with open(out / f"scored_{t}.jsonl", "w", encoding="utf-8") as w, \
             open(out / f"s_evidence_{t}.jsonl", "w", encoding="utf-8") as ev:
            for i, r in enumerate(recs, 1):
                ta, tb = r.side_a.original_text, r.side_b.original_text
                if a.mode == "v1":
                    res = s_check.score_pair(ta, tb, scorer, k=a.k_sentences, lo=a.lo, hi=a.hi)
                    score = max(res.p_fwd, res.p_rev)
                    evd = {"best_fwd": res.best_fwd, "best_rev": res.best_rev, "n_sentence_pairs": res.n_pairs}
                else:
                    res = s_check.score_pair_v2(ta, tb, scorer3, k=a.k_sentences, lo=a.lo, hi=a.hi,
                                                min_overlap=a.min_overlap, ent_hi=a.ent_hi)
                    score = res.score
                    evd = {"best_fwd": res.best, "best_rev": [res.best[1], res.best[0]],
                           "n_sentence_pairs": res.n_pairs, "n_same_subject": res.n_same_subject,
                           "best_overlap": res.best_overlap, "reason": res.reason,
                           "e_fwd": round(res.e_fwd, 4), "e_rev": round(res.e_rev, 4)}
                r.s_score_forward, r.s_score_reverse = res.p_fwd, res.p_rev
                r.s_model_forward = r.s_model_reverse = f"{a.model}|{a.mode}"
                r.s_result = res.s_result
                r = _normalize_record(r)
                w.write(json.dumps(asdict(r), ensure_ascii=False) + "\n")
                ev.write(json.dumps({"record_id": r.record_id, "version": a.mode, "score": round(score, 4),
                                     "p_fwd": round(res.p_fwd, 4), "p_rev": round(res.p_rev, 4), **evd},
                                    ensure_ascii=False) + "\n")
                dist[res.s_result] += 1
                reasons[getattr(res, "reason", "") or "v1"] += 1
                hist[min(9, int(score * 10))] += 1
                if i % 500 == 0:
                    print(f"  {t}: {i}/{len(recs)} ({time.time()-t0:.0f}s) {dict(dist)}", flush=True)
        n = len(recs)
        stats["tiers"][t] = {"pairs": n, "s_result": {k: f"{v}/{n}" for k, v in sorted(dist.items())},
                             "reasons": {k: f"{v}/{n}" for k, v in sorted(reasons.items())},
                             "score_histogram_deciles": {f"{d/10:.1f}-{(d+1)/10:.1f}": hist[d] for d in range(10)},
                             "seconds": round(time.time() - t0, 1)}
        print(f"{t}: {stats['tiers'][t]}", flush=True)
    stats["truncated_inputs"] = f"{tstats['truncated']}/{tstats['pairs']}"
    (out / "s_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
