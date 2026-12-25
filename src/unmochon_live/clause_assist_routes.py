"""Read-only endpoints for the PDF-viewer clause tooltip.

GET /ui/clause/{clause_id}                         clause text, page, bbox
GET /ui/clause/{clause_id}/explain?lang=bn|en      plain-language explanation (en = machine translated)
GET /ui/clause/{clause_id}/audio?part=clause|explanation&lang=bn|en   audio/wav

GET (not POST) because the PDF.js viewer is a static page without the UI's CSRF token. They
are safe: keyed by clause_id only (the server looks the text up itself, so arbitrary text
cannot be synthesised), side-effect free apart from caching, and still require the same
same-origin check and signed session cookie as /verified-pdf.
"""
from __future__ import annotations

import asyncio
import re
from typing import Callable

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, Response

CLAUSE_ID = re.compile(r"^.{1,300}_C\d{1,6}$", re.S)
# Not "application/pdf": download managers grab that type. PDF.js reads the bytes regardless.
DOC_MIME = "application/x-unmochon-document"


def resolve_doc(token: str, root=None):
    """base64url(relative path) -> file inside the PDF folder, or None. No traversal outside it."""
    import base64
    from pathlib import Path
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,800}", token or ""):
        return None
    try:
        rel = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None
    if root is None:
        from original_paths import PDF_ROOT as root
    base = Path(root).resolve()
    path = (base / rel).resolve()
    if not rel.lower().endswith(".pdf") or base not in path.parents or not path.is_file():
        return None
    return path


def install_clause_assist(app, check_origin: Callable, has_session: Callable, assist=None):
    state = {"assist": assist}

    def svc():
        if state["assist"] is None:
            from .clause_assist import ClauseAssist
            state["assist"] = ClauseAssist()
        return state["assist"]

    def guard(request: Request, clause_id: str):
        check_origin(request)
        if not has_session(request):
            raise HTTPException(401, "Browser session required; reload the results page")
        if not CLAUSE_ID.match(clause_id):
            raise HTTPException(404, "Unknown clause")

    headers = {"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"}

    def focus(q: str):
        # optional answer line (validated as part of the clause inside ClauseAssist.clause)
        return (q[:400],) if q else ()

    @app.get("/ui/clause/{clause_id:path}/explain", include_in_schema=False)
    async def clause_explain(clause_id: str, request: Request, lang: str = "bn", q: str = ""):
        guard(request, clause_id)
        if lang not in ("bn", "en"):
            raise HTTPException(422, "lang must be bn or en")
        res = await asyncio.to_thread(svc().explanation, clause_id, lang, *focus(q))
        if res is None:
            raise HTTPException(404, "এই ধারাটি সূচিতে নেই / clause not in index")
        return JSONResponse(res, headers=headers)

    @app.get("/ui/clause/{clause_id:path}/audio", include_in_schema=False)
    async def clause_audio(clause_id: str, request: Request, part: str = "clause", lang: str = "bn", q: str = ""):
        guard(request, clause_id)
        if part not in ("clause", "explanation") or lang not in ("bn", "en"):
            raise HTTPException(422, "part must be clause|explanation, lang bn|en")
        try:
            data, status = await asyncio.to_thread(svc().audio, clause_id, part, lang, *focus(q))
        except (ImportError, OSError, RuntimeError) as ex:
            # model missing / cannot load: tell the browser to use its own speech engine
            return JSONResponse({"fallback": "browser", "reason": type(ex).__name__}, status_code=503)
        if data is None:
            raise HTTPException(404, "Nothing to read for this clause")
        mime = "audio/wav" if data[:4] == b"RIFF" else "audio/mpeg"
        return Response(data, media_type=mime, headers={**headers, "X-TTS-Cache": status})

    @app.get("/ui/clause/{clause_id:path}/locate", include_in_schema=False)
    async def clause_locate(clause_id: str, request: Request, q: str = "", f: str = ""):
        """Rectangles of the answer line q on the clause's page of the PDF the viewer shows (f)."""
        guard(request, clause_id)
        if f.startswith("/ui/doc/"):
            pdf = resolve_doc(f[len("/ui/doc/"):])
        elif f.startswith("/ui/clause/") and f.endswith("/source"):
            pdf = await asyncio.to_thread(svc().source_pdf_path, clause_id)
        else:
            pdf = None
        if pdf is None or not q:
            return JSONResponse({"rects": [], "method": "none"}, headers=headers)
        return JSONResponse(await asyncio.to_thread(svc().locate, clause_id, q[:400], pdf), headers=headers)

    @app.get("/ui/doc/{token}", include_in_schema=False)
    async def local_doc(token: str, request: Request):
        """A PDF from the local PDF folder, addressed without ".pdf" and served with a neutral media
        type, so download managers (IDM) do not intercept it before PDF.js can read it."""
        check_origin(request)
        if not has_session(request):
            raise HTTPException(401, "Browser session required; reload the results page")
        path = resolve_doc(token)
        if path is None:
            raise HTTPException(404, "Unknown document")
        from fastapi.responses import FileResponse
        return FileResponse(path, media_type=DOC_MIME, headers=headers)

    @app.get("/ui/clause/{clause_id:path}/source", include_in_schema=False)
    async def clause_source_pdf(clause_id: str, request: Request):
        """Official PDF of the clause, served same-origin so PDF.js can show it with the highlight
        and the panel. The URL is taken from the index (never from the request)."""
        guard(request, clause_id)
        try:
            data = await asyncio.to_thread(svc().source_pdf, clause_id)
        except Exception as ex:  # network / TLS / not a PDF: the viewer shows its own error
            raise HTTPException(502, f"Official PDF could not be fetched ({type(ex).__name__})")
        if data is None:
            raise HTTPException(404, "No official PDF for this clause")
        return Response(data, media_type=DOC_MIME, headers=headers)

    @app.get("/ui/clause/{clause_id:path}", include_in_schema=False)
    async def clause_get(clause_id: str, request: Request, context: int = 0, q: str = ""):
        guard(request, clause_id)
        c = await asyncio.to_thread(svc().clause, clause_id, *focus(q))
        if c is None:
            raise HTTPException(404, "এই ধারাটি সূচিতে নেই / clause not in index")
        if context:
            c = {**c, "context": await asyncio.to_thread(svc().context, clause_id, min(int(context), 3))}
        return JSONResponse(c, headers=headers)

    return state
