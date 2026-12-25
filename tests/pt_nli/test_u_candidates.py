import importlib.util
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.modules.setdefault("chromadb", types.ModuleType("chromadb"))  # module-level import in 04/05
spec = importlib.util.spec_from_file_location("uc", ROOT / "benchmarks/pipeline/04c_u_candidates.py")
uc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(uc)


def test_saving_clause_detection():
    assert uc.has_saving("ইতোপূর্বে গৃহীত ব্যবস্থা বলবৎ থাকবে।")
    assert not uc.has_saving("পূর্বের নীতিমালা এতদ্বারা রহিত করা হলো।")


def test_detector_and_resolver_load_and_agree_on_fixture():
    det = uc._load("det", "04_u_detect.py")
    res = uc._load("res", "05_u_resolve.py")
    hit, ev, kind = det.repeal_event("প্রতিবন্ধী ভাতা নীতিমালা, ২০১৩ এতদ্বারা রহিত করা হলো।")
    assert hit and kind == "named_hereby"
    docs = ["SW_DA_2013_00_Policy_v1", "SW_DA_edu_2013_00_Policy_v1", "SW_OAA_2014_02_Gazette_v1",
            "SOCIALMin_DisaAllow_2025_01_Policy_v1"]
    _, _, _, cands = res.resolve_target(ev, "SOCIALMin_DisaAllow_2025_01_Policy_v1", docs)
    assert "SW_DA_2013_00_Policy_v1" in cands and "SW_OAA_2014_02_Gazette_v1" not in cands


def test_trace_record_id_matches_consolidation():
    import hashlib
    spec = importlib.util.spec_from_file_location("tr", ROOT / "benchmarks/pipeline/06t_trace_seed.py")
    tr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tr)
    a, b = "X_C0002", "A_C0001"
    expected = f"CAND_{hashlib.sha256('A_C0001|X_C0002'.encode()).hexdigest()[:16]}"  # 02 sorts the pair
    assert tr.record_id(a, b) == tr.record_id(b, a) == expected
