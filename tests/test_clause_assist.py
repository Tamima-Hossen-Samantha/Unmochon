import json
import io
import wave

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from unmochon_live import clause_assist as ca
from unmochon_live.clause_assist_routes import install_clause_assist

CID = "SW_DA_2013_00_Policy_v1_C0030"
TEXT = "প্রার্থীর বয়স অবশ্যই ১৮ বছর হতে হবে এবং বার্ষিক আয় অনূর্ধ্ব ৩৬,০০০ টাকা হবে।"


class Store:
    def get(self, cid):
        return {"clause_id": cid, "text": TEXT, "doc_id": "D", "ministry": "SW", "page": 5,
                "bbox": [10, 20, 300, 80]} if cid == CID else None


class Prov:
    def __init__(self, out="সহজ ব্যাখ্যা।", boom=False):
        self.name, self.model, self.out, self.boom, self.calls = "fake", "m", out, boom, 0

    def explain(self, text, facts):
        self.calls += 1
        if self.boom:
            raise RuntimeError("down")
        return self.out


class Tr:
    model_name = "nllb"
    calls = 0

    def to_english(self, t):
        Tr.calls += 1
        return "plain explanation"


class FakeTTS:
    def __init__(self, boom=False):
        self.boom, self.calls = boom, []

    def synth(self, text, lang):
        if self.boom:
            raise RuntimeError("no model")
        self.calls.append((text, lang))
        return ca.wav_bytes(__import__("numpy").zeros(160, dtype="float32"), 16000)


def svc(tmp_path, prov=None, tts=None):
    p = prov or Prov()
    return ca.ClauseAssist(store=Store(), provider_factory=lambda: p, translator=Tr(),
                           tts=tts or FakeTTS(), cache_dir=tmp_path), p


def test_explanation_cached_and_translated(tmp_path):
    s, p = svc(tmp_path)
    a = s.explanation(CID, "bn")
    assert a["explanation"] == "সহজ ব্যাখ্যা।" and a["cached"] is False and a["machine_translated"] is False
    b = s.explanation(CID, "bn")
    assert b["cached"] is True and p.calls == 1
    Tr.calls = 0
    e1, e2 = s.explanation(CID, "en"), s.explanation(CID, "en")
    assert e1["explanation"] == "plain explanation" and e1["machine_translated"] and Tr.calls == 1


def test_provider_failure_falls_back_to_template(tmp_path):
    s, _ = svc(tmp_path, prov=Prov(boom=True))
    r = s.explanation(CID, "bn")
    assert r["provider"] == "template"
    assert r["explanation"] and ("18" in r["explanation"] or "১৮" in r["explanation"])


def test_missing_clause(tmp_path):
    s, _ = svc(tmp_path)
    assert s.explanation("X_C1", "bn") is None and s.audio("X_C1", "clause", "bn") == (None, "none")


def test_audio_clause_is_bangla_and_cached(tmp_path):
    tts = FakeTTS()
    s, _ = svc(tmp_path, tts=tts)
    data, st = s.audio(CID, "clause", "en")       # clause is always read in Bangla
    assert st == "miss" and tts.calls[0][1] == "bn"
    with wave.open(io.BytesIO(data)) as w:
        assert w.getframerate() == 16000 and w.getnchannels() == 1
    assert s.audio(CID, "clause", "en")[1] == "hit" and len(tts.calls) == 1


def test_real_extractors_feed_template():
    facts = ca.extract_facts(TEXT)
    assert "extract_age" in facts and "extract_income_limit" in facts


def app_with(tmp_path, tts=None, session=True):
    app = FastAPI()
    s, _ = svc(tmp_path, tts=tts)

    def origin(req):
        if req.headers.get("sec-fetch-site") == "cross-site":
            raise HTTPException(403, "x")
    install_clause_assist(app, origin, lambda req: session, assist=s)
    return TestClient(app)


def test_routes(tmp_path):
    c = app_with(tmp_path)
    r = c.get(f"/ui/clause/{CID}")
    assert r.status_code == 200 and r.json()["page"] == 5 and r.json()["bbox"] == [10, 20, 300, 80]
    assert c.get(f"/ui/clause/{CID}/explain?lang=en").json()["machine_translated"] is True
    a = c.get(f"/ui/clause/{CID}/audio?part=explanation&lang=bn")
    assert a.status_code == 200 and a.headers["content-type"] == "audio/wav" and a.headers["x-tts-cache"] == "miss"
    assert c.get(f"/ui/clause/{CID}/audio?part=explanation&lang=bn").headers["x-tts-cache"] == "hit"
    assert c.get("/ui/clause/not-a-clause").status_code == 404
    assert c.get("/ui/clause/Y_C0001").status_code == 404
    assert c.get(f"/ui/clause/{CID}/audio?part=other").status_code == 422
    assert c.get(f"/ui/clause/{CID}", headers={"sec-fetch-site": "cross-site"}).status_code == 403


def test_routes_need_session_and_fall_back_to_browser_voice(tmp_path):
    assert app_with(tmp_path, session=False).get(f"/ui/clause/{CID}").status_code == 401
    r = app_with(tmp_path, tts=FakeTTS(boom=True)).get(f"/ui/clause/{CID}/audio?part=clause")
    assert r.status_code == 503 and r.json()["fallback"] == "browser"


def test_clause_ids_with_spaces_and_bangla_route(tmp_path):
    assert ca.parse_bbox("[1, 2, 3, 4]") == [1.0, 2.0, 3.0, 4.0]
    from unmochon_live.clause_assist_routes import CLAUSE_ID
    assert CLAUSE_ID.match("SW_DEPR_Bede, Dalit, AND Harijan_2013_00_Policy_v3_C0012")
    assert CLAUSE_ID.match("2025.07.17-495- ছোট মনি নিবাস_C0001")


def test_official_pdf_host_rules_and_fetch():
    import httpx
    assert ca.pdf_host_allowed("https://dss.gov.bd/x.pdf")
    assert ca.pdf_host_allowed("http://www.moa.gov.bd/a/b.pdf")
    assert not ca.pdf_host_allowed("https://evil.example/x.pdf")
    assert not ca.pdf_host_allowed("https://gov.bd.evil.example/x.pdf")
    assert not ca.pdf_host_allowed("file:///etc/passwd")
    assert not ca.pdf_host_allowed("https://user:pw@dss.gov.bd/x.pdf")

    def handler(req):
        if req.url.path == "/ok.pdf":
            return httpx.Response(200, content=b"%PDF-1.7 body")
        if req.url.path == "/hop":
            return httpx.Response(302, headers={"location": "/ok.pdf"})
        if req.url.path == "/away":
            return httpx.Response(302, headers={"location": "https://evil.example/x.pdf"})
        return httpx.Response(200, content=b"<html>not a pdf</html>")

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    assert ca.fetch_pdf("https://dss.gov.bd/hop", client=client).startswith(b"%PDF")
    with pytest.raises(RuntimeError):
        ca.fetch_pdf("https://dss.gov.bd/away", client=client)  # redirect off government hosts
    with pytest.raises(RuntimeError):
        ca.fetch_pdf("https://dss.gov.bd/page", client=client)  # HTML, not a PDF


def test_source_pdf_route(tmp_path, monkeypatch):
    class Assist:
        def source_pdf(self, cid):
            if cid.startswith("NOURL"):
                return None
            if cid.startswith("FAIL"):
                raise RuntimeError("tls")
            return b"%PDF-1.7"
    app = FastAPI()
    install_clause_assist(app, lambda r: None, lambda r: True, assist=Assist())
    c = TestClient(app)
    r = c.get("/ui/clause/SW_X_v1_C0001/source")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-unmochon-document")
    assert c.get("/ui/clause/NOURL_v1_C0001/source").status_code == 404
    assert c.get("/ui/clause/FAIL_v1_C0001/source").status_code == 502


def test_context_returns_neighbours_in_order(tmp_path):
    class DocStore:
        def get(self, cid):
            texts = {"D_v1_C0004": "ক।", "D_v1_C0005": "খ।", "D_v1_C0006": "গ।"}
            return {"clause_id": cid, "text": texts[cid], "page": 3} if cid in texts else None
    a = ca.ClauseAssist(store=DocStore(), provider_factory=lambda: Prov(), translator=Tr(),
                        tts=FakeTTS(), cache_dir=tmp_path)
    ctx = a.context("D_v1_C0005", 2)
    assert [c["clause_id"] for c in ctx] == ["D_v1_C0004", "D_v1_C0005", "D_v1_C0006"]
    assert [c["target"] for c in ctx] == [False, True, False]
    assert a.context("not-a-clause-id") == []


def test_chain_tts_falls_back_and_route_sends_mp3():
    class Bad:
        MODELS = {"bn": "edge:x"}
        def synth(self, t, l):
            raise OSError("offline")
    class Good:
        MODELS = {"bn": "mms"}
        def synth(self, t, l):
            return b"RIFFok"
    assert ca.ChainTTS([Bad(), Good()]).synth("ক", "bn") == b"RIFFok"
    with pytest.raises(RuntimeError):
        ca.ChainTTS([Bad()]).synth("ক", "bn")

    class Assist:
        def audio(self, cid, part, lang):
            return b"ID3\x04mp3data", "miss"
    app = FastAPI()
    install_clause_assist(app, lambda r: None, lambda r: True, assist=Assist())
    r = TestClient(app).get("/ui/clause/SW_X_v1_C0001/audio?part=clause&lang=bn")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg"


def test_resolve_doc_stays_inside_pdf_folder(tmp_path):
    import base64
    from unmochon_live.clause_assist_routes import resolve_doc
    (tmp_path / "social_welfare").mkdir()
    (tmp_path / "social_welfare" / "বিধবা A.pdf").write_bytes(b"%PDF-1.7")
    (tmp_path.parent / "secret.pdf").write_bytes(b"%PDF")
    tok = lambda s: base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")
    assert resolve_doc(tok("social_welfare/বিধবা A.pdf"), tmp_path).name == "বিধবা A.pdf"
    assert resolve_doc(tok("../secret.pdf"), tmp_path) is None
    assert resolve_doc(tok("social_welfare/x.txt"), tmp_path) is None
    assert resolve_doc("not/valid", tmp_path) is None


def test_focus_line_only_if_part_of_clause(tmp_path):
    a, _ = svc(tmp_path)
    part = " ".join(TEXT.split()[:4])
    assert a.clause(CID, part)["text"] == part
    assert a.clause(CID, "সম্পূর্ণ অন্য কোনো লেখা যা এখানে নেই")["text"] == " ".join(TEXT.split())
    assert a.clause(CID, "")["text"] == " ".join(TEXT.split())


def test_locate_line_in_text_pdf(tmp_path):
    fitz = pytest.importorskip("fitz")
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 120), "Header line of the policy", fontsize=12)
    page.insert_text((72, 400), "Applicants must be at least 18 years old", fontsize=12)
    pdf = tmp_path / "t.pdf"
    doc.save(str(pdf))
    res = ca.locate_line(pdf, 1, "Applicants must be at least 18 years old")
    assert res["method"] == "text" and len(res["rects"]) == 1
    x0, y0, x1, y1 = res["rects"][0]
    assert 380 < y1 < 420 and y1 - y0 < 30        # just that line, not the page
    assert ca.locate_line(pdf, 9, "anything at all")["rects"] == []


def test_match_line_groups_ocr_words_into_printed_lines():
    # OCR word boxes (PDF points) for a header, the answer split over two printed lines with OCR
    # noise ("বযস" for "বয়স"), then another line
    boxes = [(30, 30, 60, 40, "শিরোনাম"), (70, 30, 90, 40, "লাইন"),
             (30, 140, 40, 150, "খ"), (45, 140, 70, 150, "বযস"), (75, 140, 110, 150, "অবশ্যই"), (115, 140, 125, 150, "১৮"),
             (130, 140, 160, 150, "বছরের"), (30, 160, 60, 170, "ঊর্ধ্বে"), (65, 160, 80, 170, "হতে"), (85, 160, 100, 170, "হবে"),
             (30, 220, 40, 230, "গ"), (45, 220, 90, 230, "স্বাস্থ্যগত"), (95, 220, 120, 230, "অবস্থা")]
    rects = ca.match_line("(খ) বয়স অবশ্যই ১৮ বছরের ঊর্ধ্বে হতে হবে।", boxes)
    assert sorted(r[1] for r in rects) == [140, 160]           # the two printed lines only
    assert ca.match_line("সম্পূর্ণ আলাদা কোনো লেখা এখানে", boxes) == []


def test_locate_uses_saved_layout_word_boxes(tmp_path, monkeypatch):
    fitz = pytest.importorskip("fitz")
    doc = fitz.open()
    doc.new_page(width=600, height=800)     # scanned page: no text layer
    pdf = tmp_path / "SW_scan_v1.pdf"
    doc.save(str(pdf))
    boxes = tmp_path / "word_boxes"
    boxes.mkdir()
    # 150-dpi image of a 600x800 pt page = 1250x1667 px; answer words on one printed line at y=500px
    words = [{"text": t, "bbox": [100 + 120 * i, 500, 200 + 120 * i, 540]} for i, t in enumerate(["বয়স", "অবশ্যই", "১৮", "বছর"])]
    (boxes / "SW_scan_v1_p001.json").write_text(json.dumps(
        {"image_width": 1250, "image_height": 1667, "words": [{"text": "শিরোনাম", "bbox": [100, 100, 300, 140]}] + words},
        ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("WORD_BOX_DIR", str(boxes))
    ca._WORD_BOX_FILES.clear()
    res = ca.locate_line(pdf, 1, "বয়স অবশ্যই ১৮ বছর", doc_id="SW_scan_v1")
    assert res["method"] == "saved_word_boxes" and len(res["rects"]) == 1
    assert abs(res["rects"][0][1] - 500 * 800 / 1667) < 1      # scaled from image pixels to PDF points


def test_line_band_estimates_answer_lines_inside_clause_box():
    text = "শিরোনাম লাইন এখানে\n(ক) নাগরিকত্ব: প্রার্থীকে নাগরিক হতে হবে;\n(খ) বয়স: বয়স অবশ্যই ১৮ (আঠারো)\nবছরের ঊর্ধ্বে হতে হবে।\n(গ) স্বাস্থ্যগত অবস্থা: অক্ষম"
    band = ca.line_band(text, "(খ) বয়স: বয়স অবশ্যই ১৮ (আঠারো) বছরের ঊর্ধ্বে হতে হবে।", [50, 100, 550, 600])
    assert band == [50, 300.0, 550, 500.0]           # rows 3-4 of 5 inside the 500-pt-high box
    assert ca.line_band("one line only", "one line only", [0, 0, 10, 10]) is None


def test_line_band_caps_long_quotes_at_three_lines():
    rows = "\n".join(f"সারি {i} জেলা উপজেলা বরাদ্দ" for i in range(20))
    band = ca.line_band(rows, " ".join(f"সারি {i} জেলা উপজেলা বরাদ্দ" for i in range(20)), [0, 0, 100, 200])
    assert band[3] - band[1] <= 3 * 200 / 20 + 0.01
