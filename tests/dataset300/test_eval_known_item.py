"""Offline run of the known-item evaluation with a fake index and fake embedding models."""
import json
import sys
import types

import pytest

np = pytest.importorskip("numpy")
sys.path.insert(0, "benchmarks/dataset300")


class FakeCollection:
    def __init__(self, docs):  # docs: {clause_id: (doc_id, text)}
        self.docs = docs
        self.order = sorted(docs)

    def get(self, ids=None, include=(), limit=None, offset=0, where=None):
        ids = [i for i in (ids if ids is not None else self.order) if i in self.docs]
        if ids is not None and limit is not None:
            ids = ids[offset: offset + limit]
        out = {"ids": ids}
        if "metadatas" in include:
            out["metadatas"] = [{"doc_id": self.docs[i][0]} for i in ids]
        if "documents" in include:
            out["documents"] = [self.docs[i][1] for i in ids]
        return out


def install_fakes(monkeypatch, rows):
    docs = {}
    for q in rows:
        if q.get("source_clause_id"):
            docs[q["source_clause_id"]] = (q["source_clause_id"].rsplit("_C", 1)[0], q["question"])
    for i in range(30):
        docs[f"X_DOC_{i}_C0001"] = (f"X_DOC_{i}", f"filler clause {i}")
    col = FakeCollection(docs)
    gold = [q["source_clause_id"] for q in rows if q.get("source_clause_id")]

    class R:
        collection = col
        def _sparse(self, q, k, allowed_ids=None):  # gold at rank 1 for the first question only
            return ([gold[0]] if q.startswith(rows[0]["question"][:5]) else []) + [f"X_DOC_{i}_C0001" for i in range(k)]
        def _dense(self, q, k, where=None):
            return [f"X_DOC_{i}_C0001" for i in range(k)]
        def search(self, q, top_k=10):
            ids = self._sparse(q, top_k)
            g = next((c for c in col.order if col.docs[c][1] == q), None)
            ids = ids[:top_k - 1] + ([g] if g else [])  # gold last: only a reranker lifts it
            return [{"id": i, "text": col.docs[i][1] if i in col.docs else ""} for i in ids]
        @staticmethod
        def _rrf(rankings, k):
            sc = {}
            for rk in rankings:
                for n, d in enumerate(rk, 1):
                    sc[d] = sc.get(d, 0) + 1 / (k + n)
            return sorted(sc.items(), key=lambda x: -x[1])

    class AppBackend:  # stands in for the app's pipeline: gold at rank 2, nothing for unknown text
        def __init__(self, settings):
            self.original = types.SimpleNamespace()
        def _search(self, text, k):
            g = next((q["source_clause_id"] for q in rows if q["question"] == text and q.get("source_clause_id")), None)
            ids = ["X_DOC_0_C0001", g] if g else []
            return types.SimpleNamespace(evidence=[types.SimpleNamespace(id=i) for i in ids][:k], sufficient=bool(g))

    class CE:  # fake reranker: the clause whose text is the question itself scores highest
        def __init__(self, name, max_length=512):
            pass
        def predict(self, pairs, **kw):
            return [1.0 if c.endswith(q) else 0.0 for q, c in pairs]

    class ST:  # fake embedder: every text maps to the same direction -> deterministic ranking
        def __init__(self, name):
            pass
        def encode(self, texts, **kw):
            return np.ones((len(texts), 4), dtype="float32") / 2

    mods = {
        "unmochon_live.retrieval.hybrid": types.SimpleNamespace(HybridRetriever=R),
        "unmochon_live.retrieval.query_expansion": types.SimpleNamespace(expand=lambda t: t),
        "unmochon_live.original": types.SimpleNamespace(OriginalBackend=AppBackend),
        "unmochon_live.config": types.SimpleNamespace(Settings=types.SimpleNamespace(load=lambda: None)),
        "sentence_transformers": types.SimpleNamespace(SentenceTransformer=ST, CrossEncoder=CE),
        "dotenv": types.SimpleNamespace(load_dotenv=lambda *a, **k: None),
        "unmochon_live.retrieval": types.SimpleNamespace(config=types.SimpleNamespace(
            EMBED_MODEL="BAAI/bge-m3", CHROMADB_DIR="fake")),
    }
    for k, v in mods.items():
        monkeypatch.setitem(sys.modules, k, v)


def test_eval_runs_offline_with_extra_model(tmp_path, monkeypatch):
    import eval_known_item as ev
    from common import read_jsonl
    rows = read_jsonl("data/dataset300/questions_draft_SW.jsonl")[:40]
    install_fakes(monkeypatch, rows)
    monkeypatch.setattr(sys, "argv", ["x", "--out-dir", str(tmp_path), "--limit", "40",
                                      "--extra-models", "intfloat/multilingual-e5-base"])
    monkeypatch.setattr(ev, "make_charts", lambda *a: None)
    ev.SYSTEMS[:] = ev.BASE_SYSTEMS + [ev.FULL]
    ev.main()
    rep = json.loads((tmp_path / "known_item_report.json").read_text(encoding="utf-8"))
    assert rep["systems"] == ["BM25", "Dense (bge-m3)", "Hybrid RRF", "Dense (multilingual-e5-base)",
                              "BM25 + multilingual-e5-base RRF", "Unmochon full"]
    full = rep["answerable_all"]["Unmochon full"]
    n = full["n"]
    assert n > 0
    # fake full system always puts gold at rank 2: Hit@1 = 0, Hit@5 = 1, MRR = 0.5, nDCG = 1/log2(3)
    assert full["strict_hit@1"]["k"] == 0 and full["strict_hit@5"]["k"] == n and full["strict_hit@10"]["k"] == n
    assert full["MRR@10"] == 0.5 and full["nDCG@10"] == round(1 / np.log2(3), 3)
    assert rep["answerable_all"]["Dense (bge-m3)"]["strict_hit@10"]["k"] == 0
    assert set(rep["latency_per_query"]) == set(rep["systems"])
    header = (tmp_path / "table_systems.csv").read_text(encoding="utf-8").splitlines()[0]
    assert header.startswith("system,n,hit@1,hit@3,hit@5,hit@10,hit@5_ci95,MRR@5,MRR@5_ci95,MRR@10,nDCG@10")
    assert full["MRR@5"] == 0.5
    assert list(tmp_path.glob("emb_cache/*.npy")), "extra-model clause embeddings are cached"


def test_eval_web_offline(tmp_path, monkeypatch):
    import eval_web
    from unmochon_live.schemas import Evidence, Response

    class Engine:
        async def ask(self, q):
            ev = [Evidence(id="w", text="ফি ২০ টাকা", source_kind="official_web", source_url="https://land.gov.bd/fee")] if q.allow_web else []
            return Response(request_id="r", question=q.question, route="LIVE_SERVICE", answer="", backend="t", elapsed_ms=1,
                            status="EVIDENCE_FOUND" if q.allow_web else "NEEDS_VERIFICATION", evidence=ev,
                            action=None if q.allow_web else "REQUEST_WEB_PERMISSION")
    qfile = tmp_path / "q.jsonl"
    qfile.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in [
        {"id": "W1", "service": "land", "question": "নামজারি ফি কত?", "authority_domains": ["land.gov.bd"]},
        {"id": "W2", "service": "tin", "question": "টিআইএন কীভাবে?", "authority_domains": ["nbr.gov.bd"]}]), encoding="utf-8")
    monkeypatch.setitem(sys.modules, "unmochon_live.api", types.SimpleNamespace(make_orchestrator=lambda s: Engine()))
    monkeypatch.setattr(sys, "argv", ["x", "--out-dir", str(tmp_path), "--questions", str(qfile)])
    eval_web.main()
    s = json.loads((tmp_path / "web_eval_summary.json").read_text(encoding="utf-8"))
    assert s["permission_asked_before_web"] == "2/2" and s["questions_with_an_official_passage"] == "2/2"
    assert s["passage_from_the_right_authority"] == "1/2"   # the TIN answer came from the wrong site


def test_eval_reranker_and_dev_threshold(tmp_path, monkeypatch):
    import eval_known_item as ev
    from common import read_jsonl
    rows = read_jsonl("data/dataset300/questions_draft_SW.jsonl")[:40]
    install_fakes(monkeypatch, rows)
    fresh = tmp_path / "fresh.txt"
    fresh.write_text("বয়স্ক ভাতা কত টাকা?\n", encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["x", "--out-dir", str(tmp_path), "--limit", "40", "--rerank", "fake-reranker",
                                      "--fresh", str(fresh)])
    monkeypatch.setattr(ev, "make_charts", lambda *a: None)
    ev.SYSTEMS[:] = ev.BASE_SYSTEMS + [ev.FULL]
    ev.main()
    rep = json.loads((tmp_path / "known_item_report.json").read_text(encoding="utf-8"))
    assert rep["systems"][-2:] == ["Hybrid + reranker", "Unmochon v2"]
    # the fake reranker lifts the clause matching the question to rank 1 (some sample questions share a
    # source clause, so not all can be first); the plain hybrid never ranks it first
    assert rep["answerable_all"]["Hybrid + reranker"]["strict_hit@1"]["rate"] > rep["answerable_all"]["Hybrid RRF"]["strict_hit@1"]["rate"]
    assert rep["significance_vs_full_hit@5"]["compared_system"] == "Unmochon v2"
    assert (tmp_path / "table_heldout.csv").exists()
    v2 = rep["unmochon_v2"]
    assert v2["chosen_on"].startswith("dev") and set(v2["dev_variants"]) == {"plain", "title", "title+union", "title+union+numbers"}
    assert set(v2["flagged_not_confident"]) == {"dev", "heldout"}
    assert json.loads((tmp_path / "reranker_config.json").read_text())["model"] == "fake-reranker"
    # blind judging sheet: no system names in it; the key maps items back; judge_score turns grades into numbers
    import csv
    import judge_score
    sheet = list(csv.DictReader(open(tmp_path / "judge_sheet.csv", encoding="utf-8-sig")))
    key = json.loads((tmp_path / "judge_key.json").read_text(encoding="utf-8"))
    assert sheet and "Unmochon" not in "".join(sheet[0]) and any(k["query_id"] == "FRESH_001" for k in key["items"].values())
    grades = {r["ITEM"]: "2" for r in sheet}
    res = judge_score.score(key, grades)
    assert any(k.endswith("| fresh") for k in res)
    assert judge_score.kappa({"a": "2", "b": "0"}, {"a": "2", "b": "0"}) == 1.0


def test_reranker_training_never_uses_test_documents():
    from train_reranker import blocked_by_questions
    docs, clauses = blocked_by_questions([
        {"source_doc_id": "D1", "source_clause_id": "D1_C1", "compare_docs": ["D2"], "gold_evidence_ids": ["D3_C9"]},
        {"source_doc_id": None, "source_clause_id": None}])
    assert docs == {"D1", "D2"} and clauses == {"D1_C1", "D3_C9"}
