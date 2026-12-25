from unmochon_live.pt_nli import s_check


def fake_scorer(prem, hyp):
    # contradiction iff one side says "যোগ্য নয়" and the other says "যোগ্য।"
    out = []
    for p, h in zip(prem, hyp):
        neg_p, neg_h = "যোগ্য নয়" in p, "যোগ্য নয়" in h
        pos_p, pos_h = "যোগ্য।" in p, "যোগ্য।" in h
        out.append(0.97 if (neg_p and pos_h) or (pos_p and neg_h) else 0.02)
    return out


A = ("প্রতিবন্ধী ভাতা কর্মসূচির পটভূমি সম্পর্কে বিস্তারিত বিবরণ দেওয়া হলো। "
     "প্রতিবন্ধী ভাতাভোগী শিক্ষার্থী উপবৃত্তি পাওয়ার যোগ্য নয়।")
B = ("প্রতিবন্ধী ভাতাভোগী শিক্ষার্থী উপবৃত্তি পাওয়ার যোগ্য। "
     "আবেদন অনলাইনে গ্রহণ করা হবে এবং যাচাই করা হবে।")


def test_sentence_split_and_rule_selection():
    assert len(s_check.sentences(A)) == 2
    top = s_check.top_rule_sentences(A, 1)
    assert top == ["প্রতিবন্ধী ভাতাভোগী শিক্ষার্থী উপবৃত্তি পাওয়ার যোগ্য নয়।"]


def test_conflict_found_at_sentence_level_with_evidence():
    r = s_check.score_pair(A, B, fake_scorer, k=4)
    assert r.s_result == "true" and r.p_fwd > 0.9 and r.p_rev > 0.9
    assert "যোগ্য নয়" in r.best_fwd[0] and "যোগ্য।" in r.best_fwd[1]
    assert r.n_pairs == 4


def test_trivalent_never_guesses_true():
    assert s_check.to_trivalent(0.05, 0.08, 0.1, 0.9) == "false"
    assert s_check.to_trivalent(0.5, 0.3, 0.1, 0.9) == "unknown"
    assert s_check.to_trivalent(0.2, 0.95, 0.1, 0.9) == "true"


def test_empty_side_is_unknown():
    assert s_check.score_pair("", B, fake_scorer).s_result == "unknown"


def test_probe_reports_each_case():
    ok, rows = s_check.probe_ok(lambda p, h: [0.9, 0.9, 0.1, 0.1])
    assert ok and len(rows) == 4
    bad, _ = s_check.probe_ok(lambda p, h: [0.1] * 4)
    assert not bad


# ---------------- v2
def fake_scorer3(prem, hyp):
    return [(c, 0.01 if c > 0.5 else 0.9) for c in fake_scorer(prem, hyp)]


def test_v2_finds_same_subject_conflict():
    r = s_check.score_pair_v2(A, B, fake_scorer3, k=4)
    assert r.s_result == "true" and r.score > 0.9 and r.n_same_subject >= 1
    assert "যোগ্য নয়" in r.best[0] + r.best[1]


def test_v2_different_subject_is_no_conflict():
    other = "সার ডিলার নিয়োগের জন্য উপজেলা কৃষি অফিসার আবেদন যাচাই করবেন।"
    r = s_check.score_pair_v2(A, other, lambda p, h: [(0.99, 0.0)] * len(p), k=4)
    assert r.s_result == "unknown" and r.reason == "no aligned sentence pair"


def test_v2_one_direction_only_is_not_conflict():
    calls = {"n": 0}

    def asym(p, h):  # contradiction only in the first (forward) call
        calls["n"] += 1
        return [(0.99, 0.0) if calls["n"] == 1 else (0.02, 0.9) for _ in p]
    r = s_check.score_pair_v2(A, B, asym, k=4)
    # strong contradiction one way, entailment the other: not a conflict, but not proof of
    # compatibility either -> unknown
    assert r.s_result == "unknown" and r.score == 0.0


def test_overlap_measure():
    assert s_check.overlap(A, B) > 0.15
    assert s_check.overlap("সার ডিলার নিয়োগ", "প্রতিবন্ধী ভাতা উপবৃত্তি") == 0.0


def test_v2_false_requires_positive_compatibility():
    compat = s_check.score_pair_v2(A, B, lambda p, h: [(0.02, 0.95)] * len(p), k=4)
    assert compat.s_result == "false" and compat.reason.startswith("aligned: compatible (entailment)")
    neutral = s_check.score_pair_v2(A, B, lambda p, h: [(0.03, 0.10)] * len(p), k=4)
    assert neutral.s_result == "unknown" and "indeterminate" in neutral.reason


def test_v2_false_blocked_by_one_way_contradiction_elsewhere():
    # pair 0 agrees strongly; another aligned pair contradicts strongly in ONE direction only
    calls = {"n": 0}

    def mixed(p, h):
        calls["n"] += 1
        first = calls["n"] == 1
        return [(0.02, 0.95) if i == 0 else ((0.95, 0.01) if first else (0.05, 0.3)) for i in range(len(p))]
    r = s_check.score_pair_v2(A, B, mixed, k=4, min_overlap=0.0)
    assert r.s_result == "unknown" and "contradiction signal" in r.reason


def test_v2_false_blocked_when_rules_left_uncompared():
    a = A + " ভাতার পরিমাণ মাসিক ৫০০ টাকা নির্ধারণ করা হবে এবং প্রতি বছর পর্যালোচনা হবে।"
    b = B + " ঋণ গ্রহীতা দশ কিস্তিতে সার্ভিস চার্জসহ ফেরত দিবেন এবং সঞ্চয় করবেন।"
    r = s_check.score_pair_v2(a, b, lambda p, h: [(0.02, 0.95)] * len(p), k=4, min_overlap=0.15)
    assert r.s_result == "unknown" and "uncompared" in r.reason
