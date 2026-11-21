"""
Generate realistic citizen-style test questions from the corpus via Ollama.

Two-step decoupled generation:
  1. Clause -> "real-world situation" in English (LLM sees clause)
  2. Situation -> 3 citizen-style Bengali questions (LLM does NOT see clause)

Decoupling prevents the LLM from echoing clause phrasing — the hallmark
of fake-looking synthetic QA sets.

Output: data/benchmark/test_questions_auto_v1.json (same schema as hand set)
Resumable via data/benchmark/_gen_checkpoint.json
"""
from __future__ import annotations
import argparse
import json
import random
import re
import time
from pathlib import Path

import chromadb
import requests

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CHROMA_DIR = "C:/unmochon_cache/chromedb_v3"
COLLECTION = "unmochon_clauses"
OLLAMA_URL = "http://localhost:11434/api/generate"
OUT_PATH = PROJECT_ROOT / "tests" / "benchmark" / "test_questions_auto_v1.json"
CKPT = PROJECT_ROOT / "data" / "benchmark" / "_gen_checkpoint.json"

MINISTRIES = ["Social Welfare", "Agriculture", "Disaster Management"]

SITUATION_PROMPT = """Below is a clause from a Bangladesh government policy document.

In ONE short sentence (under 25 words, in English), describe what real-world
situation or life problem this clause is relevant to. Think "when would a
citizen need this information?" — describe the human circumstance, not the
clause content.

Rules:
- Do NOT quote the clause.
- Do NOT use the clause's specific numbers, program names, or policy jargon.
- Describe the general situation only.

Clause (Bengali):
<<<
{clause}
>>>

Situation (one sentence, English):"""

QUESTIONS_PROMPT = """A Bangladeshi citizen is facing this situation:
<<<
{situation}
>>>

They open a search box on their phone and want to find information. They do
NOT know which government document has the answer.

Write 3 short Bengali questions they would TYPE into a search box. Not spoken,
not formal — typed. Like a tired person messaging.

Rules:
- Each question 3 to 12 words only.
- Natural Bangla, no policy jargon.
- Do NOT mention any document name, law number, section, "অনুচ্ছেদ",
  "নীতিমালা", "ধারা", or "অনুযায়ী".
- Vary the three:
  Q1: personal context ("আমার বাবা", "আমার গ্রামে", "আমি")
  Q2: short keyword-style, how someone googles
  Q3: direct question with clear intent, no personal context

Return ONLY the 3 questions, one per line. No numbering, no explanation.
"""

STRUCTURAL_REFS = [
    "অনুচ্ছেদ", "ধারা", "নীতিমালা অনুযায়ী", "আইন অনুযায়ী", "অনুসারে",
    "এই নীতিমালা", "এই আইন", "section", "clause", "according to",
]


def ollama_call(prompt: str, model: str, max_retries: int = 2) -> str:
    for attempt in range(max_retries + 1):
        try:
            r = requests.post(
                OLLAMA_URL,
                json={"model": model, "prompt": prompt, "stream": False,
                      "options": {"temperature": 0.7, "num_predict": 200}},
                timeout=600,
            )
            r.raise_for_status()
            return r.json().get("response", "").strip()
        except Exception as e:
            if attempt == max_retries:
                raise
            print(f"  Ollama error (attempt {attempt+1}): {e}; retry")
            time.sleep(2)
    return ""


def is_usable_clause(text: str, doc_id: str) -> bool:
    if not text or len(text) < 60 or len(text) > 1200:
        return False
    skip_prefixes = ("Cover_", "000 Cover", "Monitoring", "3008(5)")
    if any(doc_id.startswith(p) for p in skip_prefixes):
        return False
    letters = sum(1 for c in text if c.isalpha())
    if letters < len(text) * 0.4:
        return False
    return True


def sample_clauses(target_per_ministry: int, seed: int = 42):
    random.seed(seed)
    client = chromadb.PersistentClient(CHROMA_DIR)
    col = client.get_collection(COLLECTION)
    picks = []
    for ministry in MINISTRIES:
        r = col.get(where={"ministry": ministry}, limit=20000,
                    include=["documents", "metadatas"])
        pool = []
        for cid, text, meta in zip(r["ids"], r["documents"], r["metadatas"]):
            if is_usable_clause(text, meta.get("doc_id", "")):
                pool.append({"clause_id": cid, "text": text,
                             "doc_id": meta.get("doc_id", ""),
                             "ministry": ministry})
        if len(pool) <= target_per_ministry:
            picks.extend(pool)
            print(f"  {ministry}: {len(pool)} usable, took all")
        else:
            picks.extend(random.sample(pool, target_per_ministry))
            print(f"  {ministry}: {len(pool)} usable, sampled {target_per_ministry}")
    random.shuffle(picks)
    return picks


def parse_questions(raw: str) -> list[str]:
    out = []
    for ln in raw.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        ln = re.sub(r"^(\d+[\.\)]\s*|Q\d+[:\.]\s*|[\-\*•]\s*)", "", ln).strip()
        if ln and not ln.lower().startswith(("here are", "below are", "these are")):
            out.append(ln)
    return out


def passes_filter(q: str) -> tuple[bool, str]:
    if not q.strip():
        return False, "empty"
    if len(q) > 180:
        return False, "too_long"
    if len(q) < 8:
        return False, "too_short"
    for pat in STRUCTURAL_REFS:
        if pat in q.lower():
            return False, f"ref:{pat[:20]}"
    return True, "ok"


def main(args):
    picks = sample_clauses(args.per_ministry)
    print(f"\nSampled {len(picks)} clauses total\n")

    out_qs = []
    done = set()
    stats = {"situations": 0, "raw_qs": 0, "kept": 0,
             "rejected": 0, "reasons": {}}
    if CKPT.exists() and not args.fresh:
        prev = json.loads(CKPT.read_text(encoding="utf-8"))
        out_qs = prev.get("questions", [])
        done = {q["source_clause_id"] for q in out_qs}
        stats = prev.get("stats", stats)
        print(f"Resuming — {len(done)} done, {len(out_qs)} kept\n")

    counter = len(out_qs) + 1
    for i, p in enumerate(picks, 1):
        if p["clause_id"] in done:
            continue
        print(f"[{i}/{len(picks)}] {p['ministry']}  {p['clause_id']}")
        try:
            situation = ollama_call(
                SITUATION_PROMPT.format(clause=p["text"][:1000]), args.model)
            stats["situations"] += 1
        except Exception as e:
            print(f"  FAIL step 1: {e}")
            continue
        if not situation:
            print("  (empty situation)")
            continue
        print(f"  situation: {situation[:90]}")

        try:
            raw = ollama_call(
                QUESTIONS_PROMPT.format(situation=situation), args.model)
        except Exception as e:
            print(f"  FAIL step 2: {e}")
            continue

        qs = parse_questions(raw)
        stats["raw_qs"] += len(qs)
        kept = 0
        for q in qs:
            ok, reason = passes_filter(q)
            if ok:
                out_qs.append({
                    "id": f"A{counter:04d}",
                    "bn": q,
                    "ministry": p["ministry"],
                    "expected_docs": [p["doc_id"]],
                    "source_clause_id": p["clause_id"],
                    "source_situation": situation,
                    "generation_model": args.model,
                })
                counter += 1
                kept += 1
                stats["kept"] += 1
            else:
                stats["rejected"] += 1
                stats["reasons"][reason] = stats["reasons"].get(reason, 0) + 1
        print(f"  kept {kept}/{len(qs)}")

        if i % 5 == 0:
            CKPT.write_text(
                json.dumps({"questions": out_qs, "stats": stats},
                           ensure_ascii=False, indent=2), encoding="utf-8")

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps({
        "meta": {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                 "model": args.model,
                 "clauses_sampled": len(picks),
                 "stats": stats},
        "questions": out_qs,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    if CKPT.exists():
        CKPT.unlink()

    print("\n" + "=" * 60)
    print("DONE")
    print("=" * 60)
    print(f"Clauses processed:   {stats['situations']}")
    print(f"Raw questions:       {stats['raw_qs']}")
    print(f"Kept:                {stats['kept']}")
    print(f"Rejected:            {stats['rejected']}")
    for reason, n in sorted(stats["reasons"].items(), key=lambda x: -x[1]):
        print(f"  {n:4d}  {reason}")
    print(f"\nOutput: {OUT_PATH}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--per-ministry", type=int, default=67)
    p.add_argument("--model", type=str, default="gemma3:12b")
    p.add_argument("--fresh", action="store_true")
    main(p.parse_args())