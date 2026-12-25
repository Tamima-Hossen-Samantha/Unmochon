"""Clause assist: clause lookup, plain-language explanation, translation, text-to-speech.

Backs the PDF-viewer tooltip. Everything is keyed by clause_id: the server looks the text up
itself, so the endpoints cannot be used to synthesise or translate arbitrary text.

Providers (env):
  EXPLANATION_PROVIDER = gemini | ollama | template   (default gemini, falls back to template)
  OLLAMA_URL (default http://127.0.0.1:11434), OLLAMA_MODEL (default qwen2.5:7b-instruct)
  TRANSLATION_MODEL    (default facebook/nllb-200-distilled-600M)
  TTS_MODEL_BN / TTS_MODEL_EN (default facebook/mms-tts-ben / facebook/mms-tts-eng)
  UNMOCHON_TTS_CACHE   (default data/tts_cache)

Heavy models load lazily, once, and every output is cached on disk by content hash.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import threading
import unicodedata
import wave
from pathlib import Path
from typing import Any, Callable, Optional

ROOT = Path(__file__).resolve().parents[2]
CACHE = Path(os.getenv("UNMOCHON_TTS_CACHE", str(ROOT / "data" / "tts_cache")))
MAX_TTS_CHARS = 1500
_LOCK = threading.Lock()


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s or "")


def _h(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:32]



# ------------------------------------------------------------------ official PDF fetch
PDF_MAX_BYTES = 60 * 1024 * 1024


def pdf_host_allowed(url: str) -> bool:
    from urllib.parse import urlsplit
    u = urlsplit(url)
    host = (u.hostname or "").lower().rstrip(".")
    extra = {h.strip().lower() for h in os.environ.get("UNMOCHON_PDF_HOSTS", "").split(",") if h.strip()}
    return (u.scheme in ("http", "https") and not u.username and not u.password
            and (host == "gov.bd" or host.endswith(".gov.bd") or host in extra))


def fetch_pdf(url: str, client=None) -> bytes:
    """GET with manual redirects (each hop re-validated), a size cap and a %PDF check."""
    import httpx
    from urllib.parse import urljoin
    own = client is None
    from .web import tls_verify
    client = client or httpx.Client(timeout=30.0, follow_redirects=False, verify=tls_verify(),
                                    headers={"User-Agent": "Mozilla/5.0 (Unmochon policy viewer)"})
    try:
        for _ in range(5):
            if not pdf_host_allowed(url):
                raise RuntimeError("PDF host not allowed")
            with client.stream("GET", url) as r:
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    url = urljoin(url, r.headers["location"])
                    continue
                if r.status_code != 200:
                    raise RuntimeError(f"HTTP {r.status_code}")
                buf = bytearray()
                for chunk in r.iter_bytes():
                    buf += chunk
                    if len(buf) > PDF_MAX_BYTES:
                        raise RuntimeError("PDF too large")
                if not bytes(buf[:1024]).lstrip().startswith(b"%PDF"):
                    raise RuntimeError("Not a PDF")
                return bytes(buf)
        raise RuntimeError("Too many redirects")
    finally:
        if own:
            client.close()


# ------------------------------------------------------------------ answer line position on the page
def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[\w\u0980-\u09ff]+", nfc(text).lower()) if len(w) > 1]


_WORD_BOX_FILES: dict = {}


def stored_word_boxes(doc_id: str, page_no: int):
    """Word boxes saved by layout_analysis/pipeline/4_extract_word_boxes.py (Tesseract, 150-dpi page
    images): {"image_width", "image_height", "words": [{"text", "bbox"}]}. Files are named
    "<pdf name>_p<page>.json"; clause doc_ids can be truncated titles, so match by prefix (as
    9_inference.py does), using docs/long_filename_mapping.json for shortened file names."""
    folder = Path(os.getenv("WORD_BOX_DIR") or "layout_analysis/data/word_boxes")
    if not doc_id or not folder.is_dir():
        return None
    if str(folder) not in _WORD_BOX_FILES:
        mapping = Path("docs/long_filename_mapping.json")
        reverse = {v: k for k, v in json.loads(mapping.read_text(encoding="utf-8")).items()} if mapping.exists() else {}
        _WORD_BOX_FILES[str(folder)] = [(nfc(reverse.get(f.name, f.name)), f) for f in folder.glob("*.json")]
    suffix, prefix = f"_p{page_no:03d}.json", nfc(doc_id).strip()[:40]
    for original, f in _WORD_BOX_FILES[str(folder)]:
        if original.endswith(suffix) and original.startswith(prefix):
            return json.loads(f.read_text(encoding="utf-8"))
    return None


def locate_line(pdf: Path, page_no: int, line: str, doc_id: str = "") -> dict:
    """Rectangles (PDF points, top-left origin) of `line` on page `page_no`: exact text-layer search;
    else the word boxes already saved by the layout pipeline (no OCR); else the project's own OCR
    (scripts/ocr_pipeline) if it is installed. Fuzzy word matching, one rectangle per printed line."""
    import fitz  # PyMuPDF
    with fitz.open(str(pdf)) as doc:
        if not 1 <= page_no <= len(doc):
            return {"rects": [], "method": "none"}
        page = doc[page_no - 1]
        for probe in (line, " ".join(line.split()[:6])):
            hits = page.search_for(probe) if len(probe) >= 8 else []
            if hits:
                return {"rects": [[r.x0, r.y0, r.x1, r.y1] for r in hits], "method": "text"}
        saved = stored_word_boxes(doc_id, page_no)
        if saved and saved.get("words") and saved.get("image_width"):
            sx, sy = page.rect.width / saved["image_width"], page.rect.height / saved["image_height"]
            boxes = [(w["bbox"][0] * sx, w["bbox"][1] * sy, w["bbox"][2] * sx, w["bbox"][3] * sy, w["text"])
                     for w in saved["words"]]
            rects = match_line(line, boxes)
            if rects:
                return {"rects": rects, "method": "saved_word_boxes"}
        try:
            import pytesseract
            if os.getenv("STAGE4_TESSERACT"):  # tesseract.exe not on PATH (Windows)
                pytesseract.pytesseract.tesseract_cmd = os.getenv("STAGE4_TESSERACT")
            from scripts.ocr_pipeline.ocr import extract_page_text
            page_ocr = extract_page_text(page)
        except Exception:  # noqa: BLE001  (OCR tools not installed in this environment)
            return {"rects": [], "method": "none"}
    rects = match_line(line, page_ocr.get("word_boxes") or [])
    return {"rects": rects, "method": page_ocr.get("ocr_method", "ocr") if rects else "none"}


def line_band(clause_text: str, line: str, bbox) -> Optional[list]:
    """The OCR pipeline stored each clause with one printed line per text line, and one box around
    the whole clause. Find which of those lines hold the answer and return that band of the box
    (proportional estimate, no OCR). None if the clause has too few lines to tell."""
    rows = [r for r in clause_text.split("\n") if r.strip()]
    target = _words(line)
    if not bbox or len(rows) < 3 or not target:
        return None
    head, tail = set(target[:6]), set(target[-6:])
    score = lambda r, ws: len(ws & set(_words(r)))
    first = max(range(len(rows)), key=lambda i: score(rows[i], head))
    # at most 3 printed lines: a long quote (e.g. a table chunk) should mark where it starts,
    # not paint the whole table
    last = min(max(range(first, len(rows)), key=lambda i: score(rows[i], tail)), first + 2)
    if score(rows[first], head) < 2:
        return None
    x0, y0, x1, y1 = bbox
    step = (y1 - y0) / len(rows)
    return [x0, round(y0 + first * step, 2), x1, round(y0 + (last + 1) * step, 2)]


def match_line(line: str, boxes: list) -> list:
    """boxes: (x0, y0, x1, y1, word) in reading order. Finds the run of words that best matches the
    line (OCR spelling tolerated) and returns one rectangle per printed line of that run."""
    import difflib
    target = _words(line)
    words = [(ws[0], b[:4]) for b in boxes if len(ws := _words(str(b[4]))) == 1]
    if not target or not words:
        return []
    tset = set(target)
    hit = [w in tset or any(difflib.SequenceMatcher(None, w, t).ratio() >= 0.8 for t in tset) for w, _ in words]
    n, best, start = len(target), 0, 0
    for i in range(len(words)):
        score = sum(hit[i:i + n])
        if score > best:
            best, start = score, i
    if best < max(2, 0.4 * n):
        return []
    rows: list = []  # group the matched words into printed lines by vertical overlap
    for j in range(start, min(len(words), start + n)):
        if not hit[j]:
            continue
        x0, y0, x1, y1 = words[j][1]
        row = next((r for r in rows if min(r[3], y1) - max(r[1], y0) > 0.5 * min(r[3] - r[1], y1 - y0)), None)
        if row:
            row[:] = [min(row[0], x0), min(row[1], y0), max(row[2], x1), max(row[3], y1)]
        else:
            rows.append([x0, y0, x1, y1])
    return [[round(v, 2) for v in r] for r in rows]


# ------------------------------------------------------------------ clause store
class ClauseStore:
    """Read-only clause lookup in the live Chroma collection."""

    def __init__(self, path: Optional[str] = None, collection: str = "unmochon_clauses"):
        self._path, self._name, self._col = path, collection, None

    def _collection(self):
        if self._col is None:
            import chromadb
            path = self._path
            if not path:
                from original_paths import CHROMADB_DIR
                path = CHROMADB_DIR
            self._col = chromadb.PersistentClient(path=str(path)).get_collection(self._name)
        return self._col

    def get(self, clause_id: str) -> Optional[dict]:
        got = self._collection().get(ids=[clause_id], include=["documents", "metadatas"])
        if not got["ids"]:
            return None
        m = got["metadatas"][0] or {}
        return {"clause_id": clause_id, "text": got["documents"][0] or "", "doc_id": m.get("doc_id"),
                "ministry": m.get("ministry"), "page": m.get("page_number"),
                "bbox": parse_bbox(m.get("bbox")), "source_url": m.get("source_url") or None}


def parse_bbox(raw: Any) -> Optional[list[float]]:
    """bbox is stored as a list or a string like '[x1, y1, x2, y2]'. Returns 4 floats or None."""
    if raw in (None, "", "None", "null"):
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            nums = re.findall(r"-?\d+(?:\.\d+)?", raw)
            raw = [float(x) for x in nums]
    try:
        vals = [float(x) for x in raw]
    except (TypeError, ValueError):
        return None
    if len(vals) != 4 or vals[2] <= vals[0] or vals[3] <= vals[1]:
        return None
    return vals


# ------------------------------------------------------------------ facts
def extract_facts(text: str, min_conf: float = 0.6) -> dict:
    """Run all 10 rule-based extractors; return {extractor_name: {value, confidence}}."""
    from unmochon_live.retrieval.extractors import EXTRACTORS_FOR_INTENT
    out = {}
    for fns in EXTRACTORS_FOR_INTENT.values():
        for fn in fns:
            try:
                value, conf = fn(text)
            except Exception:  # noqa: BLE001 - one bad extractor must not kill the tooltip
                continue
            if value and conf >= min_conf:
                out[fn.__name__] = {"value": value, "confidence": conf}
    return out


# ------------------------------------------------------------------ explanation providers
OLLAMA_PROMPT = (
    "নিচের সরকারি নীতিমালার ধারাটি একজন সাধারণ নাগরিকের জন্য সহজ বাংলায় ২-৩ বাক্যে ব্যাখ্যা করুন।\n"
    "নিয়ম: ধারায় যা নেই এমন কোনো তথ্য, সংখ্যা বা শর্ত যোগ করবেন না। সংখ্যা ও টাকার পরিমাণ হুবহু রাখুন। "
    "শুধু ব্যাখ্যাটি লিখুন।\n\nধারা:\n{clause}\n\nসহজ ব্যাখ্যা:"
)


class TemplateProvider:
    name = "template"

    def explain(self, text: str, facts: dict) -> Optional[str]:
        from chatbot.scripts.explainer import _build_template_explanation
        return _build_template_explanation(facts)


class GeminiProvider:
    name = "gemini"

    def explain(self, text: str, facts: dict) -> Optional[str]:
        from chatbot.scripts.explainer import build_plain_explanation
        return build_plain_explanation(text, facts)


class OllamaProvider:
    name = "ollama"

    def __init__(self, url: Optional[str] = None, model: Optional[str] = None, timeout: float = 90):
        self.url = (url or os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")).rstrip("/")
        self.model = model or os.getenv("OLLAMA_MODEL", "qwen2.5:7b-instruct")
        self.timeout = timeout

    def explain(self, text: str, facts: dict) -> Optional[str]:
        import httpx
        r = httpx.post(f"{self.url}/api/generate", timeout=self.timeout, json={
            "model": self.model, "prompt": OLLAMA_PROMPT.format(clause=text[:2500]), "stream": False,
            "options": {"temperature": 0.2, "num_predict": 300}})
        r.raise_for_status()
        return (r.json().get("response") or "").strip() or None


def get_provider(name: Optional[str] = None):
    name = (name or os.getenv("EXPLANATION_PROVIDER", "ollama")).lower()
    return {"ollama": OllamaProvider, "template": TemplateProvider}.get(name, GeminiProvider)()


def explain(text: str, provider=None) -> dict:
    """Explanation with fallback chain provider -> template. Never raises."""
    facts = extract_facts(text)
    provider = provider or get_provider()
    for p in (provider, TemplateProvider()):
        try:
            out = p.explain(text, facts)
        except Exception as e:  # noqa: BLE001
            out = None
            err = f"{p.name}: {type(e).__name__}"
        else:
            err = None
        if out:
            return {"explanation": out.strip(), "provider": p.name, "facts": list(facts), "error": err}
        if p.name == "template":
            break
    return {"explanation": None, "provider": "none", "facts": list(facts),
            "error": "no extractable facts and no LLM output"}


# ------------------------------------------------------------------ numbers -> words (for TTS)
_BN_0_99 = ("শূন্য এক দুই তিন চার পাঁচ ছয় সাত আট নয় দশ এগারো বারো তেরো চৌদ্দ পনেরো ষোল সতেরো আঠারো "
            "উনিশ বিশ একুশ বাইশ তেইশ চব্বিশ পঁচিশ ছাব্বিশ সাতাশ আঠাশ ঊনত্রিশ ত্রিশ একত্রিশ বত্রিশ "
            "তেত্রিশ চৌত্রিশ পঁয়ত্রিশ ছত্রিশ সাঁইত্রিশ আটত্রিশ ঊনচল্লিশ চল্লিশ একচল্লিশ বিয়াল্লিশ "
            "তেতাল্লিশ চুয়াল্লিশ পঁয়তাল্লিশ ছেচল্লিশ সাতচল্লিশ আটচল্লিশ ঊনপঞ্চাশ পঞ্চাশ একান্ন "
            "বাহান্ন তিপ্পান্ন চুয়ান্ন পঞ্চান্ন ছাপ্পান্ন সাতান্ন আটান্ন ঊনষাট ষাট একষট্টি বাষট্টি "
            "তেষট্টি চৌষট্টি পঁয়ষট্টি ছেষট্টি সাতষট্টি আটষট্টি ঊনসত্তর সত্তর একাত্তর বাহাত্তর "
            "তিয়াত্তর চুয়াত্তর পঁচাত্তর ছিয়াত্তর সাতাত্তর আটাত্তর ঊনআশি আশি একাশি বিরাশি তিরাশি "
            "চুরাশি পঁচাশি ছিয়াশি সাতাশি আটাশি ঊননব্বই নব্বই একানব্বই বিরানব্বই তিরানব্বই "
            "চুরানব্বই পঁচানব্বই ছিয়ানব্বই সাতানব্বই আটানব্বই নিরানব্বই").split()
assert len(_BN_0_99) == 100
_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_EN_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
            "fifteen sixteen seventeen eighteen nineteen").split()
_EN_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def bn_number_words(n: int) -> str:
    """Bangla words using the South-Asian scale (koti, lakh, hajar, shoto)."""
    if n < 100:
        return _BN_0_99[n]
    parts = []
    for div, word in ((10_000_000, "কোটি"), (100_000, "লক্ষ"), (1000, "হাজার"), (100, "শত")):
        if n >= div:
            q, n = divmod(n, div)
            parts.append(f"{bn_number_words(q)} {word}")
    if n:
        parts.append(_BN_0_99[n])
    return " ".join(parts)


def en_number_words(n: int) -> str:
    if n < 20:
        return _EN_ONES[n]
    if n < 100:
        t, o = divmod(n, 10)
        return _EN_TENS[t] + ("-" + _EN_ONES[o] if o else "")
    for div, word in ((10_000_000, "crore"), (100_000, "lakh"), (1000, "thousand"), (100, "hundred")):
        if n >= div:
            q, r = divmod(n, div)
            return f"{en_number_words(q)} {word}" + (f" {en_number_words(r)}" if r else "")
    return str(n)


_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def speakable(text: str, lang: str) -> str:
    """Make digits pronounceable: MMS-TTS silently drops digit characters."""
    t = nfc(text).translate(_BN_DIGITS)
    words = bn_number_words if lang == "bn" else en_number_words
    point = " দশমিক " if lang == "bn" else " point "

    def rep(m):
        s = m.group(0).replace(",", "")
        whole, _, frac = s.partition(".")
        try:
            out = words(int(whole))
        except ValueError:
            return m.group(0)
        if frac:
            out += point + " ".join(words(int(d)) for d in frac)
        return f" {out} "
    t = _NUM.sub(rep, t)
    t = t.replace("/-", " টাকা " if lang == "bn" else " taka ").replace("%", " শতাংশ " if lang == "bn" else " percent ")
    return " ".join(t.split())


def chunks(text: str, max_len: int = 220) -> list[str]:
    """Split on sentence ends (। . ? !), then hard-wrap long sentences on spaces."""
    out = []
    for sent in re.split(r"(?<=[।.!?;])\s+", text):
        sent = sent.strip()
        while len(sent) > max_len:
            cut = sent.rfind(" ", 0, max_len)
            cut = cut if cut > 40 else max_len
            out.append(sent[:cut])
            sent = sent[cut:].strip()
        if sent:
            out.append(sent)
    return out


# ------------------------------------------------------------------ translation (bn -> en)
class Translator:
    def __init__(self, model_name: Optional[str] = None):
        self.model_name = model_name or os.getenv("TRANSLATION_MODEL", "facebook/nllb-200-distilled-600M")
        self._tok = self._model = None

    def to_english(self, text: str) -> str:
        from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
        with _LOCK:
            if self._model is None:
                self._tok = AutoTokenizer.from_pretrained(self.model_name, src_lang="ben_Beng")
                self._model = AutoModelForSeq2SeqLM.from_pretrained(self.model_name)
        out = []
        for c in chunks(nfc(text), 300):
            enc = self._tok(c, return_tensors="pt", truncation=True, max_length=400)
            gen = self._model.generate(**enc, max_new_tokens=400,
                                       forced_bos_token_id=self._tok.convert_tokens_to_ids("eng_Latn"))
            out.append(self._tok.batch_decode(gen, skip_special_tokens=True)[0])
        return " ".join(out)


# ------------------------------------------------------------------ text-to-speech
class TTS:
    MODELS = {"bn": os.getenv("TTS_MODEL_BN", "facebook/mms-tts-ben"),
              "en": os.getenv("TTS_MODEL_EN", "facebook/mms-tts-eng")}

    def __init__(self):
        self._loaded: dict[str, tuple] = {}

    def _load(self, lang: str):
        if lang not in self._loaded:
            from transformers import AutoTokenizer, VitsModel
            name = self.MODELS[lang]
            self._loaded[lang] = (AutoTokenizer.from_pretrained(name), VitsModel.from_pretrained(name).eval())
        return self._loaded[lang]

    def synth(self, text: str, lang: str) -> bytes:
        import numpy as np
        import torch
        with _LOCK:
            tok, model = self._load(lang)
        rate = model.config.sampling_rate
        pieces = []
        silence = np.zeros(int(rate * 0.25), dtype=np.float32)
        for c in chunks(speakable(text, lang)):
            enc = tok(c, return_tensors="pt")
            if enc["input_ids"].shape[-1] < 2:
                continue
            with torch.inference_mode():
                wav = model(**enc).waveform[0].cpu().numpy().astype(np.float32)
            pieces += [wav, silence]
        audio = np.concatenate(pieces) if pieces else silence
        return wav_bytes(audio, rate)


class EdgeTTS:
    """Microsoft Edge neural voices (bn-BD Nabanita / Pradeep): natural Bangla speech. Needs
    internet and the `edge-tts` package; the (public) clause text is sent to Microsoft's service.
    Returns MP3 bytes."""
    VOICES = {"bn": os.getenv("TTS_VOICE_BN", "bn-BD-NabanitaNeural"),
              "en": os.getenv("TTS_VOICE_EN", "en-US-JennyNeural")}
    MODELS = {k: "edge:" + v for k, v in VOICES.items()}
    suffix = "mp3"

    def synth(self, text: str, lang: str) -> bytes:
        import asyncio
        import edge_tts
        spoken = re.sub(r"\s*/-", " টাকা", text) if lang == "bn" else text

        async def run():
            data = bytearray()
            async for chunk in edge_tts.Communicate(spoken, self.VOICES[lang], rate="-5%").stream():
                if chunk.get("type") == "audio":
                    data += chunk["data"]
            return bytes(data)

        out = asyncio.run(run())
        if not out:
            raise RuntimeError("edge-tts returned no audio")
        return out


class ChainTTS:
    """Natural voice first (Edge), offline MMS if that fails (no internet / package missing)."""

    def __init__(self, engines):
        self.engines = engines
        self.MODELS = engines[0].MODELS

    def synth(self, text: str, lang: str) -> bytes:
        last = None
        for e in self.engines:
            try:
                return e.synth(text, lang)
            except Exception as ex:  # noqa: BLE001
                last = ex
        raise RuntimeError(f"no TTS engine worked: {type(last).__name__}")


def default_tts():
    engine = os.getenv("TTS_ENGINE", "edge").lower()
    if engine == "mms":
        return TTS()
    try:
        import edge_tts  # noqa: F401
    except ImportError:
        return TTS()
    return ChainTTS([EdgeTTS(), TTS()])


def wav_bytes(audio, rate: int) -> bytes:
    import numpy as np
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


# ------------------------------------------------------------------ service (what the endpoints call)
class ClauseAssist:
    def __init__(self, store=None, provider_factory: Callable = get_provider, translator=None, tts=None,
                 cache_dir: Optional[Path] = None):
        self.store = store or ClauseStore()
        self.provider_factory = provider_factory
        self.translator = translator or Translator()
        self.tts = tts or default_tts()
        self.cache = Path(cache_dir or CACHE)
        self.pdf_cache = Path(os.environ.get("UNMOCHON_PDF_CACHE") or "data/pdf_cache")

    def _cached(self, key: str, suffix: str):
        p = self.cache / f"{key}.{suffix}"
        return p, (p.read_bytes() if p.exists() else None)

    def _store(self, p: Path, data: bytes):
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(p)

    def clause(self, clause_id: str, focus: Optional[str] = None) -> Optional[dict]:
        """focus: the answer line shown to the user. Used instead of the whole (sometimes page-long)
        index chunk ONLY if it is literally part of that chunk, so no arbitrary text gets through."""
        c = self.store.get(clause_id)
        if c:
            c["text"] = " ".join(nfc(c["text"]).split())
            f = " ".join(nfc(focus or "").replace("…", "").split())
            if len(f) >= 8 and f in c["text"]:
                c["full_text"], c["text"] = c["text"], f
        return c

    def context(self, clause_id: str, n: int = 2) -> list[dict]:
        """Neighbouring clauses of the same document (ids differ only in the _C number), in order,
        so a clause can be shown in its place when there is no PDF page to highlight."""
        m = re.match(r"^(.*_C)(\d+)$", clause_id)
        if not m:
            return []
        prefix, num, width = m.group(1), int(m.group(2)), len(m.group(2))
        out = []
        for k in range(num - n, num + n + 1):
            if k < 0:
                continue
            cid = f"{prefix}{k:0{width}d}"
            c = self.clause(cid) if k != num else self.clause(clause_id)
            if c:
                out.append({"clause_id": cid, "text": c["text"], "page": c.get("page"), "target": k == num})
        return out

    def source_pdf(self, clause_id: str) -> Optional[bytes]:
        """The clause's official PDF, fetched by the server so it opens in our viewer (highlight +
        panel) instead of downloading. The URL comes from the index, never from the browser, and must
        be an http(s) government host; redirects are re-checked; size and %PDF magic are enforced."""
        c = self.store.get(clause_id)
        url = (c or {}).get("source_url")
        if not url or not pdf_host_allowed(url):
            return None
        key = hashlib.sha256(("pdf|" + url).encode("utf-8")).hexdigest()
        p = self.pdf_cache / f"{key}.pdf"
        if p.exists():
            return p.read_bytes()
        data = fetch_pdf(url)
        self._store(p, data)
        return data

    def source_pdf_path(self, clause_id: str) -> Optional[Path]:
        if self.source_pdf(clause_id) is None:
            return None
        url = self.store.get(clause_id)["source_url"]
        return self.pdf_cache / (hashlib.sha256(("pdf|" + url).encode("utf-8")).hexdigest() + ".pdf")

    def locate(self, clause_id: str, focus: str, pdf: Path) -> dict:
        """Where the answer line sits on the clause's page, as PDF-point rectangles (top-left origin),
        so the viewer marks that line only. Text layer first; scanned pages are read with OCR."""
        c = self.clause(clause_id, focus)
        if not c or not c.get("page") or c["text"] != " ".join(nfc(focus).replace("…", "").split()):
            return {"rects": [], "method": "none"}
        key = _h("locate", str(pdf), str(c["page"]), c["text"])
        p, hit = self._cached(key, "json")
        if hit:
            return json.loads(hit)
        res = locate_line(pdf, int(c["page"]), c["text"], c.get("doc_id") or "")
        if not res["rects"]:  # no text layer, no saved word boxes, no OCR: estimate from the index
            raw = self.store.get(clause_id) or {}
            band = line_band(raw.get("text") or "", c["text"], parse_bbox(raw.get("bbox")))
            res = {"rects": [band], "method": "estimated_from_ocr_lines"} if band else res
        self._store(p, json.dumps(res).encode("utf-8"))
        return res

    def explanation(self, clause_id: str, lang: str = "bn", focus: Optional[str] = None) -> Optional[dict]:
        c = self.clause(clause_id, focus)
        if not c:
            return None
        provider = self.provider_factory()
        key = _h("explain", provider.name, getattr(provider, "model", ""), c["text"])
        p, hit = self._cached(key, "json")
        if hit:
            res = json.loads(hit)
            res["cached"] = True
        else:
            res = explain(c["text"], provider)
            res["cached"] = False
            if res["explanation"]:
                self._store(p, json.dumps(res, ensure_ascii=False).encode("utf-8"))
        res.update(clause_id=clause_id, lang="bn", machine_translated=False)
        if lang == "en" and res["explanation"]:
            k2 = _h("en", self.translator.model_name if hasattr(self.translator, "model_name") else "", res["explanation"])
            p2, hit2 = self._cached(k2, "txt")
            if hit2:
                en = hit2.decode("utf-8")
            else:
                en = self.translator.to_english(res["explanation"])
                self._store(p2, en.encode("utf-8"))
            res.update(explanation=en, lang="en", machine_translated=True)
        return res

    def audio(self, clause_id: str, part: str, lang: str, focus: Optional[str] = None) -> tuple[Optional[bytes], str]:
        """Returns (audio bytes or None, cache_status). part: clause | explanation."""
        if part == "clause":
            c = self.clause(clause_id, focus)
            text = c["text"] if c else None
            lang = "bn"  # the clause itself is Bangla
        else:
            e = self.explanation(clause_id, lang, focus)
            text = e and e["explanation"]
        if not text:
            return None, "none"
        text = text[:MAX_TTS_CHARS]
        model = getattr(self.tts, "MODELS", TTS.MODELS).get(lang, "")
        suffix = "mp3" if str(model).startswith("edge:") else "wav"
        p, hit = self._cached(_h("tts", lang, model, text), suffix)
        if hit:
            return hit, "hit"
        data = self.tts.synth(text, lang)
        self._store(p, data)
        return data, "miss"
