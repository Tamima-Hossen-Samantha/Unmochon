import numpy as np
import pytest

from unmochon_live.pt_nli import candgen

rank_bm25 = pytest.importorskip("rank_bm25")


DOCS = [
    ["বয়স্ক", "ভাতা", "মাসিক", "500", "টাকা"],
    ["বয়স্ক", "ভাতা", "মাসিক", "600", "টাকা", "প্রদান"],
    ["প্রতিবন্ধী", "ভাতা", "উপবৃত্তি"],
    ["প্রতিবন্ধী", "শিক্ষা", "উপবৃত্তি", "উপবৃত্তি"],
    ["সার", "বিতরণ", "আদেশ"],
    ["কৃষি", "সার", "ভর্তুকি"],
]
DOC_IDS = ["A", "B", "C", "D", "E", "F"]


def test_bm25_matrix_matches_rank_bm25():
    w, vocab = candgen.bm25_weights(DOCS)
    q = candgen.bm25_query_matrix(DOCS, vocab)
    ours = (q @ w.T).toarray()
    ref = rank_bm25.BM25Okapi(DOCS)
    for i, toks in enumerate(DOCS):
        expected = ref.get_scores(list(set(toks)))
        np.testing.assert_allclose(ours[i], expected, rtol=1e-9, atol=1e-12)


def test_bm25_topk_excludes_same_doc_and_self():
    codes = candgen.encode_docs(["A", "A", "C", "D", "E", "F"])
    elig = np.ones(6, dtype=bool)
    res = dict(candgen.bm25_topk(DOCS, codes, elig, k=3))
    assert all(ci != 1 for ci, _ in res[0])  # same doc A
    assert all(ci != 0 for ci, _ in res[0])  # self
    assert res[2][0][0] == 3  # disability <-> disability-stipend


def test_bm25_no_shared_terms_not_returned():
    codes = candgen.encode_docs(DOC_IDS)
    elig = np.ones(6, dtype=bool)
    res = dict(candgen.bm25_topk(DOCS, codes, elig, k=5))
    assert 4 not in [ci for ci, _ in res[0]]  # fertilizer shares nothing with old-age


def test_dense_topk_cosine_and_masks():
    emb = np.array([[1, 0], [0.9, 0.1], [0, 1], [0.1, 0.9], [1, 1], [-1, 0]], dtype=np.float32)
    codes = candgen.encode_docs(["A", "B", "C", "C", "E", "F"])
    elig = np.array([1, 1, 1, 1, 1, 0], dtype=bool)
    res = dict(candgen.dense_topk(emb, codes, elig, k=2))
    assert 5 not in res  # ineligible is not a query
    assert [ci for ci, _ in res[0]] == [1, 4]
    assert all(ci != 3 for ci, _ in res[2])  # same doc C
    for hits in res.values():
        assert all(ci != 5 for ci, _ in hits)  # ineligible is not a candidate
        scores = [s for _, s in hits]
        assert scores == sorted(scores, reverse=True)


def test_directional_record_format_matches_02_input():
    recs = list(candgen.directional_records(["x", "y"], "dense", [(0, [(1, 0.5)])], k=10))
    assert recs == [{"q": "x", "c": "y", "lane": "dense", "rank": 1, "score": 0.5, "budget_k": 10}]


def test_eligibility_min_chars():
    assert candgen.eligibility(["short", "x" * 50, None], 40).tolist() == [False, True, False]
