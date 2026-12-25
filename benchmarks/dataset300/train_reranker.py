"""Teach the reranker our policy documents, without touching any test document.

1. Pick clauses from document series that NO Unmochon-300 question was written from (dev or held-out),
   and drop any clause that is a near copy (cosine >= 0.90) of a question's gold clause.
2. The local Ollama model writes 3 citizen questions per clause: Bangla, Bangla with typos, Banglish.
3. Hard negatives: other clauses the hybrid search returns for that question.
4. Fine-tune the cross-encoder (word embeddings frozen) and save it.

Then evaluate on the unchanged test questions:
  python benchmarks/dataset300/train_reranker.py --out model_cache/unmochon-reranker
  python benchmarks/dataset300/eval_known_item.py --out-dir results/poster_eval_v3 --rerank model_cache/unmochon-reranker --banglish
Generated questions are saved as they are made (--pairs), so a stopped run resumes where it left off.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "src"))
from common import read_jsonl  # noqa: E402

PROMPT = """নিচের সরকারি নীতিমালার অংশটি পড়ুন। একজন সাধারণ নাগরিক এই অংশ থেকে উত্তর পাওয়া যায় এমন একটি প্রশ্ন কীভাবে করবেন?
অংশের হুবহু বাক্য কপি করবেন না, সাধারণ মানুষের ভাষায় লিখুন। শুধু এই JSON দিন:
{{"bn": "<বাংলা প্রশ্ন>", "typo": "<একই প্রশ্ন, তাড়াহুড়ায় টাইপ করা, ২-৩টি বানান ভুলসহ>", "banglish": "<একই প্রশ্ন ইংরেজি অক্ষরে (Banglish)>"}}

অংশ:
{clause}"""


def blocked_by_questions(rows):
    """Documents and clauses any Unmochon-300 question (dev or held-out) depends on."""
    docs, clauses = set(), set()
    for q in rows:
        docs.update(d for d in [q.get("source_doc_id")] + (q.get("compare_docs") or []) if d)
        clauses.update(c for c in [q.get("source_clause_id")] + (q.get("gold_evidence_ids") or []) if c)
    return docs, clauses


def family(doc_id):
    """Same-series key: 'DM_Baby_Food_<letter no. 12>' and 'DM_Baby_Food_<Gaibandha>' share 'dm_baby'."""
    d = (doc_id or "").lower()
    return "_".join(d.split("_")[:2]) if "_" in d else " ".join(d.split()[:3])


def ask_ollama(clause, timeout=90):
    import httpx
    r = httpx.post(os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/") + "/api/generate", timeout=timeout,
                   json={"model": os.getenv("OLLAMA_MODEL", "qwen2.5:7b-instruct"), "format": "json", "stream": False,
                         "prompt": PROMPT.format(clause=clause[:1500]), "options": {"temperature": 0.7, "num_predict": 700}})
    d = json.loads(r.json().get("response") or "{}")
    return [v.strip() for v in (d.get("bn"), d.get("typo"), d.get("banglish")) if isinstance(v, str) and len(v.strip()) > 8]


def words(t):
    return set(re.findall(r"[\wঀ-৿]+", (t or "").lower()))


def train(examples, a):
    """Plain PyTorch fine-tuning (no extra packages): binary cross-entropy on (question, clause) pairs."""
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer, get_linear_schedule_with_warmup
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    tok = AutoTokenizer.from_pretrained(a.base)
    model = AutoModelForSequenceClassification.from_pretrained(a.base, num_labels=1).to(dev)
    for p in model.base_model.embeddings.parameters():
        p.requires_grad = False  # keep the multilingual vocabulary as it is; less memory, less forgetting
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=a.lr, weight_decay=0.01)
    steps = a.epochs * ((len(examples) + a.batch - 1) // a.batch)
    sched = get_linear_schedule_with_warmup(opt, int(0.1 * steps), steps)
    scaler = torch.cuda.amp.GradScaler(enabled=dev == "cuda")
    loss_fn = torch.nn.BCEWithLogitsLoss()
    model.train()
    step = 0
    for ep in range(a.epochs):
        random.Random(ep).shuffle(examples)
        for b in range(0, len(examples), a.batch):
            chunk = examples[b:b + a.batch]
            enc = tok([x[0] for x in chunk], [x[1] for x in chunk], truncation=True, max_length=384,
                      padding=True, return_tensors="pt").to(dev)
            y = torch.tensor([x[2] for x in chunk], device=dev)
            with torch.autocast(device_type=dev, enabled=dev == "cuda"):
                loss = loss_fn(model(**enc).logits.view(-1).float(), y)
            opt.zero_grad()
            scaler.scale(loss).backward()
            scaler.unscale_(opt)
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(opt)
            scaler.update()
            sched.step()
            step += 1
            if step % 200 == 0 or step == steps:
                print(f"  training step {step}/{steps}  loss {loss.item():.3f}", flush=True)
    Path(a.out).mkdir(parents=True, exist_ok=True)
    model.save_pretrained(a.out)
    tok.save_pretrained(a.out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(REPO / "model_cache" / "unmochon-reranker"))
    ap.add_argument("--base", default="BAAI/bge-reranker-v2-m3")
    ap.add_argument("--pairs", default=str(REPO / "results" / "reranker_train_questions.jsonl"))
    ap.add_argument("--n", type=int, default=1000, help="clauses to write questions for")
    ap.add_argument("--negatives", type=int, default=3)
    ap.add_argument("--epochs", type=int, default=1)
    ap.add_argument("--batch", type=int, default=4)
    ap.add_argument("--lr", type=float, default=1e-5)
    a = ap.parse_args()

    from dotenv import load_dotenv
    load_dotenv(REPO / ".env")
    import numpy as np
    from unmochon_live.original import looks_garbled
    from unmochon_live.retrieval.hybrid import HybridRetriever

    rows = [q for m in ("SW", "AG", "DM") for q in read_jsonl(REPO / "data" / "dataset300" / f"questions_draft_{m}.jsonl")]
    bad_docs, bad_clauses = blocked_by_questions(rows)
    r = HybridRetriever()
    ids, texts, metas, embs = [], [], [], []
    for off in range(0, r.collection.count(), 2000):
        g = r.collection.get(include=["documents", "metadatas", "embeddings"], limit=2000, offset=off)
        ids += g["ids"]; texts += g["documents"]; metas += [m or {} for m in g["metadatas"]]; embs += list(g["embeddings"])
    E = np.asarray(embs, dtype="float32")
    E /= np.linalg.norm(E, axis=1, keepdims=True) + 1e-9
    gold = [i for i, c in enumerate(ids) if c in bad_clauses]
    near_copy = (E @ E[gold].T).max(axis=1) >= 0.90 if gold else np.zeros(len(ids), bool)
    bad_families = {family(d) for d in bad_docs}
    pool = [i for i in range(len(ids)) if family(metas[i].get("doc_id")) not in bad_families and ids[i] not in bad_clauses
            and not near_copy[i] and 150 <= len(texts[i] or "") and not looks_garbled(SimpleNamespace(text=texts[i], metadata=metas[i]))]
    print(f"clauses: {len(ids)} | usable for training (no test document or its series, no near copy): {len(pool)}", flush=True)
    random.Random(13).shuffle(pool)
    pool = pool[: a.n]

    pairs_path = Path(a.pairs)
    pairs_path.parent.mkdir(parents=True, exist_ok=True)
    allowed = {ids[i] for i in pool}
    done = {d["clause_id"]: d for d in read_jsonl(pairs_path) if d["clause_id"] in allowed} if pairs_path.exists() else {}
    with open(pairs_path, "a", encoding="utf-8") as f:
        for n, i in enumerate(pool, 1):
            if ids[i] in done:
                continue
            try:
                qs = ask_ollama(texts[i])
            except Exception as e:  # noqa: BLE001
                print(f"  ollama failed on {ids[i]}: {e}", flush=True)
                continue
            done[ids[i]] = {"clause_id": ids[i], "questions": qs}
            f.write(json.dumps(done[ids[i]], ensure_ascii=False) + "\n"); f.flush()
            if n % 50 == 0:
                print(f"  questions written for {n}/{len(pool)} clauses", flush=True)

    text_of = dict(zip(ids, texts))
    examples = []  # (question, clause text, label)
    for d in done.values():
        pos = text_of.get(d["clause_id"])
        if not pos:
            continue
        for q in d["questions"]:
            examples.append((q, pos[:2000], 1.0))
            negs = [c for c in r.search(q, top_k=30) if c["id"] != d["clause_id"]
                    and len(words(c["text"]) & words(pos)) < 0.6 * max(1, len(words(pos)))]
            examples += [(q, c["text"][:2000], 0.0) for c in negs[: a.negatives]]
    print(f"training pairs: {len(examples)} from {len(done)} clauses", flush=True)
    train(examples, a)
    (Path(a.out) / "unmochon_training.json").write_text(json.dumps({
        "base": a.base, "clauses": len(done), "pairs": len(examples), "epochs": a.epochs, "lr": a.lr,
        "excluded": "every document series any Unmochon-300 question was written from, and near copies (cos>=0.90) of gold clauses"},
        indent=1), encoding="utf-8")
    print(f"saved -> {a.out}")


if __name__ == "__main__":
    main()
