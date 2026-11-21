"""Validator fixture smoke test — paste draft → comparison → source page.
FastAPI version, matches the live src/unmochon_live/api.py stack.

Runs on port 8001 so it doesn't collide with the live app on 8000.
No model inference. Four hard-coded fixtures prove end-to-end plumbing:
- SW_006: compatibility addition (S=false, U=false → live=false)
- SW_002: temporal non-overlap (S=true, T=false → live=false)
- Synthetic live conflict (S=true, T=true, U=false → live=true)
- Synthetic scoped override (S=true, T=true, U=true → live=false)
"""
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from fastapi import FastAPI, Form, HTTPException
from fastapi.responses import HTMLResponse, FileResponse, PlainTextResponse

from src.unmochon_live.pt_nli.contract import (
    ComparisonRecord, SideRecord, SourceAnchor, Applicability,
    make_draft_id, now_iso, _normalize_record,
)

# ---- adjust to where your raw PDFs actually live ----
PDF_ROOT_CANDIDATES = [
    Path(r"G:\Capston\Unmochon\data\raw_pdfs"),
    Path(r"G:\Capston\Unmochon\raw_pdfs"),
    Path(r"G:\Capston\Unmochon\data"),
]

app = FastAPI(title="Unmochon Validator Fixture")


# ---------- fixtures ----------

def _mk(record_id, side_a, side_b, s, t, u):
    rec = ComparisonRecord(
        record_id=record_id,
        pipeline_version="fixture_v1",
        created=now_iso(),
        side_a=side_a, side_b=side_b,
        s_result=s, t_result=t, u_result=u,
    )
    return _normalize_record(rec)


def fixture_sw006(draft_text: str) -> ComparisonRecord:
    did = make_draft_id(draft_text, "fixture_v1")
    return _mk(
        f"FIX_SW006_{did}",
        SideRecord(
            anchor=SourceAnchor(
                doc_id="SocialMin_OldAgeAll_2013_00_Policy_v1.pdf",
                page_pdf=6, page_printed=5,
                clause_id="SocialMin_OldAgeAll_2013_00_Policy_v1.pdf_C0015",
                section="১১.২. ভাতা প্রদানের জন্য প্রচার ও দরখাস্ত আহ্বান",
            ),
            original_text="উপজেলা পর্যায়ে (সকল শ্রেণীর পৌরসভাসহ) বয়স্কভাতা গ্রহণে আগ্রহী ব্যক্তিগণকে উপজেলা সমাজসেবা কর্মকর্তা বরাবর... আবেদন করতে হবে।",
            applicability=Applicability(
                program="OAA", applicant_group="all candidates",
                procedure_step="application_submission", effective_dates="2013 onward",
            ),
        ),
        SideRecord(
            anchor=SourceAnchor(
                doc_id="SW_MULTI_2025_10_Circular_v2", page_pdf=1,
                clause_id="SW_MULTI_2025_10_Circular_v2_C0001",
                section="opening + instructions 6, 7",
            ),
            original_text=draft_text,
            applicability=Applicability(
                program="OAA (multi-program circular)",
                applicant_group="FY 2025-26 online applicants",
                procedure_step="application_submission (adds online channel)",
                effective_dates="FY 2025-26 cycle",
            ),
        ),
        s="false", t="unknown", u="false",
    )


def fixture_sw002(draft_text: str) -> ComparisonRecord:
    did = make_draft_id(draft_text, "fixture_v1")
    return _mk(
        f"FIX_SW002_{did}",
        SideRecord(
            anchor=SourceAnchor(
                doc_id="SocialMin_OldAgeAll_2025_11_Webpage_v1.pdF", page_pdf=3,
                section="বয়স্কভাতার কালানুক্রমিক বৃদ্ধি — FY 2013-14",
            ),
            original_text="অর্থবছর ২০১৩-১৪ | জনপ্রতি মাসিক ভাতার হার (টাকায়) ৩০০",
            applicability=Applicability(
                program="OAA", applicant_group="all beneficiaries",
                procedure_step="rate", effective_dates="FY 2013-14",
            ),
        ),
        SideRecord(
            anchor=SourceAnchor(
                doc_id="SocialMin_OldAgeAll_2025_11_Webpage_v1.pdF", page_pdf=3,
                section="বয়স্কভাতার কালানুক্রমিক বৃদ্ধি — FY 2025-26",
            ),
            original_text=draft_text,
            applicability=Applicability(
                program="OAA", applicant_group="all beneficiaries",
                procedure_step="rate", effective_dates="FY 2025-26",
            ),
        ),
        s="true", t="false", u="unknown",
    )


def fixture_synthetic_live_conflict(draft_text: str) -> ComparisonRecord:
    did = make_draft_id(draft_text, "fixture_v1")
    return _mk(
        f"FIX_SYN_LIVE_{did}",
        SideRecord(
            anchor=SourceAnchor(doc_id="SYNTHETIC_DOC_A", page_pdf=1, section="§3(1)"),
            original_text="Eligible applicants must be at least 65 years old.",
            applicability=Applicability(
                program="SYNTHETIC_OAA", applicant_group="all applicants",
                procedure_step="eligibility", effective_dates="2020 onward",
            ),
        ),
        SideRecord(
            anchor=SourceAnchor(doc_id="SYNTHETIC_DOC_B_DRAFT", section="draft clause"),
            original_text=draft_text,
            applicability=Applicability(
                program="SYNTHETIC_OAA", applicant_group="all applicants",
                procedure_step="eligibility", effective_dates="2024 onward",
            ),
        ),
        s="true", t="true", u="false",
    )


def fixture_synthetic_scoped_override(draft_text: str) -> ComparisonRecord:
    did = make_draft_id(draft_text, "fixture_v1")
    return _mk(
        f"FIX_SYN_OVERRIDE_{did}",
        SideRecord(
            anchor=SourceAnchor(doc_id="SYNTHETIC_DOC_C", page_pdf=1, section="§7"),
            original_text="Applications must be submitted in person at the district office during November.",
            applicability=Applicability(
                program="SYNTHETIC_OAA", applicant_group="all applicants",
                procedure_step="application_submission", effective_dates="November 2025",
            ),
        ),
        SideRecord(
            anchor=SourceAnchor(doc_id="SYNTHETIC_DOC_D_DRAFT", section="draft override"),
            original_text=draft_text,
            applicability=Applicability(
                program="SYNTHETIC_OAA", applicant_group="District X applicants only",
                procedure_step="application_submission", effective_dates="November 2025",
            ),
        ),
        s="true", t="true", u="true",
    )


def match_fixture(draft_text: str) -> ComparisonRecord:
    low = draft_text.lower()
    if "online" in low or "অনলাইন" in draft_text or "dss.bhata" in low:
        return fixture_sw006(draft_text)
    if "৬৫০" in draft_text or "৩০০" in draft_text or "rate" in low or "ভাতার হার" in draft_text:
        return fixture_sw002(draft_text)
    if "replace" in low or "প্রতিস্থাপন" in draft_text or "supersede" in low or "রহিত" in draft_text:
        return fixture_synthetic_scoped_override(draft_text)
    return fixture_synthetic_live_conflict(draft_text)


# ---------- rendering ----------

def anchor_link(anc: SourceAnchor) -> str:
    if not anc.doc_id:
        return "(no source)"
    if anc.doc_id.startswith("SYNTHETIC_"):
        return f"<em>{anc.doc_id}</em> (synthetic, no PDF)"
    page_q = f"&page={anc.page_pdf}" if anc.page_pdf else ""
    page_txt = f" page {anc.page_pdf}" if anc.page_pdf else ""
    return f'<a href="/pdf?doc_id={anc.doc_id}{page_q}" target="_blank">{anc.doc_id}{page_txt}</a>'


INDEX_HTML = """<!doctype html><html><body style="font-family: system-ui, sans-serif; max-width: 900px; margin: 2em auto;">
<h1>Unmochon Validator — fixture smoke test</h1>
<p>Paste a draft clause. Keyword matcher routes to one of four fixtures.</p>
<form method="POST" action="/validate">
<textarea name="draft" rows="8" style="width:100%; font-size:14px;" placeholder="e.g. Online applications will be accepted from 13 October to 6 November 2025 at dss.bhata.gov.bd/online-application.">Online applications will be accepted from 13 October to 6 November 2025 at dss.bhata.gov.bd/online-application.</textarea>
<br><button type="submit" style="padding: 0.5em 1em; margin-top: 1em;">Validate</button>
</form>
<p style="color: #666; font-size: 12px;">Hints: words like "online", "rate", "৬৫০", "replace" route to different fixtures.</p>
</body></html>"""


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return INDEX_HTML


@app.post("/validate", response_class=HTMLResponse)
def validate(draft: str = Form(...)) -> str:
    draft = draft.strip()
    if not draft:
        raise HTTPException(status_code=400, detail="No draft text provided")
    rec = match_fixture(draft)
    color = {"true": "#c62828", "false": "#2e7d32", "unknown": "#f9a825"}[rec.decision]
    return f"""<!doctype html><html><body style="font-family: system-ui, sans-serif; max-width: 900px; margin: 2em auto;">
<h1>Validator result</h1>
<p><a href="/">← Paste another draft</a></p>
<div style="background: {color}; color: white; padding: 1em; border-radius: 4px; margin: 1em 0;">
  <strong>Decision:</strong> {rec.decision} &nbsp; <span style="opacity: 0.8;">({rec.decision_reason})</span>
</div>
<h2>Compared clauses</h2>
<h3>Side A (indexed)</h3>
<p>Source: {anchor_link(rec.side_a.anchor)}</p>
<blockquote style="border-left: 3px solid #999; padding-left: 1em; color: #333;">{rec.side_a.original_text}</blockquote>
<h3>Side B (draft)</h3>
<p>Source: {anchor_link(rec.side_b.anchor)}</p>
<blockquote style="border-left: 3px solid #999; padding-left: 1em; color: #333;">{rec.side_b.original_text}</blockquote>
<h2>PT-NLI dimensions</h2>
<table style="border-collapse: collapse;">
<tr><td style="padding: 4px 12px;">S (semantic conflict)</td><td><strong>{rec.s_result}</strong></td></tr>
<tr><td style="padding: 4px 12px;">T (temporal overlap)</td><td><strong>{rec.t_result}</strong></td></tr>
<tr><td style="padding: 4px 12px;">U (supersession)</td><td><strong>{rec.u_result}</strong></td></tr>
</table>
<p style="color: #999; font-size: 12px; margin-top: 2em;">Fixture: <code>{rec.record_id}</code></p>
</body></html>"""


@app.get("/pdf")
def pdf(doc_id: str, page: int | None = None):
    if not doc_id:
        raise HTTPException(status_code=400, detail="doc_id required")

    pdf_root = None
    for candidate in PDF_ROOT_CANDIDATES:
        if candidate.exists():
            pdf_root = candidate
            break
    if pdf_root is None:
        return PlainTextResponse(
            f"No PDF root found. Tried: {[str(p) for p in PDF_ROOT_CANDIDATES]}. "
            f"Edit PDF_ROOT_CANDIDATES in validator_fixture.py.",
            status_code=500,
        )

    matches = [f for f in pdf_root.rglob("*.pdf") if doc_id.lower() in f.stem.lower()]
    if not matches:
        alt = doc_id.replace("SW_MULTI_", "").replace("_v2", "")
        matches = [f for f in pdf_root.rglob("*.pdf") if alt.lower() in f.stem.lower()]
    if not matches:
        return PlainTextResponse(
            f"PDF not found for doc_id={doc_id}. Searched {pdf_root}.",
            status_code=404,
        )

    return FileResponse(str(matches[0]), media_type="application/pdf")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8001)