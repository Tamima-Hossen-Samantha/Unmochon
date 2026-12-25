import csv
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("ev", ROOT / "benchmarks/pipeline/03s_eval_labels.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)


def test_eval_counts_and_sweep(tmp_path):
    labels = [("r1", "C", 0.95), ("r2", "C", 0.5), ("r3", "N", 0.92), ("r4", "N", 0.05), ("r5", "?", 0.9)]
    rows = [{"pair_no": str(i), "record_id": r, "LABEL": l} for i, (r, l, _) in enumerate(labels, 1)]
    scores = {r: {"record_id": r, "score": s} for r, _, s in labels}
    out = ev.evaluate([x for x in rows if x["LABEL"] in "CN"], scores, 0.1, 0.9)
    t = out["three_valued_at_lo_hi"]
    assert out["labelled_C"] == 2 and out["labelled_N"] == 2
    assert t["precision_of_true"] == "1/2"          # r1 correct, r3 wrong
    assert t["recall_of_C_as_true"] == "1/2"
    assert t["decided(not unknown)"] == "3/4"
    b = {x["threshold"]: x for x in out["binary_threshold_sweep"]}
    assert b[0.5]["recall"] == "2/2" and b[0.5]["precision"] == "2/3"
