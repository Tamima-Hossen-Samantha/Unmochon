import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("pf", ROOT / "benchmarks/pipeline/02b_prefilter.py")
pf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pf)

RULE = "আবেদনকারীর বয়স অবশ্যই ১৮ বছরের ঊর্ধ্বে হতে হবে এবং বার্ষিক আয় সর্বোচ্চ সীমা প্রযোজ্য।"
TABLE = "১২৩৪ ৫৬৭৮ ৯০১২ ৩৪৫৬ ৭৮৯০ ১২৩৪ ৫৬৭৮ টাকা হবে"
BLURB = "এই নীতিমালা সর্বসাধারণের অবগতির জন্য প্রকাশ করা যাইতেছে"


def rec(doc_a, doc_b, ta=RULE, tb=RULE, rank=1, prog_a=None, prog_b=None):
    side = lambda d, t, p: {"anchor": {"doc_id": d}, "original_text": t, "applicability": {"program": p}}
    return {"side_a": side(doc_a, ta, prog_a), "side_b": side(doc_b, tb, prog_b),
            "retrieval_provenance": [{"lane": "dense", "rank": rank, "score": 0.9}]}


MIN = {"SW_DA_edu_2013_00_Policy_v1": "SW", "SOCIALMin_DisaAllow_2025_01_Policy_v1": "SW",
       "SW_MED_2018_08_Policy_v1": "SW", "X_AG_doc": "AG"}


def test_normative_filters_tables_and_boilerplate():
    assert pf.normative(RULE) and not pf.normative(TABLE) and not pf.normative(BLURB)


def test_same_family_editions_are_T1():
    # the hand-verified disability fixture pair must land in T1
    t, _ = pf.tier(rec("SW_DA_edu_2013_00_Policy_v1", "SOCIALMin_DisaAllow_2025_01_Policy_v1"), MIN, 3, 2)
    assert t == "T1"


def test_same_ministry_other_family_needs_rank():
    assert pf.tier(rec("SW_DA_edu_2013_00_Policy_v1", "SW_MED_2018_08_Policy_v1", rank=2), MIN, 3, 2)[0] == "T2"
    assert pf.tier(rec("SW_DA_edu_2013_00_Policy_v1", "SW_MED_2018_08_Policy_v1", rank=7), MIN, 3, 2)[0] is None


def test_cross_ministry_and_non_normative():
    assert pf.tier(rec("SW_MED_2018_08_Policy_v1", "X_AG_doc", rank=1), MIN, 3, 2)[0] == "T3"
    assert pf.tier(rec("SW_MED_2018_08_Policy_v1", "X_AG_doc", tb=TABLE), MIN, 3, 2) == (None, "not_normative")


def test_reports_and_allocation_orders_are_dropped():
    m = dict(MIN, **{"কৃষি মন্ত্রণালয়ের বার্ষিক প্রতিবেদন ২০২০-২১": "AG", "কৃষি মন্ত্রণালয়ের বার্ষিক প্রতিবেদন ২০২১-২২": "AG",
                     "DM_Dry_Food_শুকনা ও অন্যান্য খাবার বরাদ্দ": "DM", "EGPP বাস্তবায়ন নির্দেশিকা": "DM",
                     "EGPP বাস্তবায়ন নির্দেশিকা ২০২৫": "DM", "DM_EGPP-Allocation_Budget Allocation": "DM"})
    assert pf.tier(rec("কৃষি মন্ত্রণালয়ের বার্ষিক প্রতিবেদন ২০২০-২১", "কৃষি মন্ত্রণালয়ের বার্ষিক প্রতিবেদন ২০২১-২২"), m, 3, 2) == (None, "non_policy_doc")
    assert pf.tier(rec("DM_EGPP-Allocation_Budget Allocation", "EGPP বাস্তবায়ন নির্দেশিকা"), m, 3, 2) == (None, "non_policy_doc")
    # guideline editions of the same programme are kept
    assert pf.tier(rec("EGPP বাস্তবায়ন নির্দেশিকা", "EGPP বাস্তবায়ন নির্দেশিকা ২০২৫"), m, 3, 2)[0] == "T1"
    # the disability fixture must still survive
    assert pf.tier(rec("SW_DA_edu_2013_00_Policy_v1", "SOCIALMin_DisaAllow_2025_01_Policy_v1"), m, 3, 2)[0] == "T1"


def test_sale_is_not_purchase():
    # "বিক্রয়" (sale) contains "ক্রয়" (purchase); the policy must not be dropped
    assert not pf.non_policy("নন-ইউরিয়া সার আমদানি, বিক্রয় এবং ভর্তুকি বিতরণ পদ্ধতি", "P:x")
    assert pf.non_policy("DM_Annual-Purchase_Plan", "D:x") and pf.non_policy("কম্বল ক্রয়ের নিমিত্ত", "D:x")
