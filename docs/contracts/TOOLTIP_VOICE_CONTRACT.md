# Contract: Clause tooltip + voice read-out (Team B / Codex)

Status: v2, 2026-11-26 — IMPLEMENTED by Claude (src/unmochon_live/clause_assist*.py, UI/static/pdfjs/web/unmochon_tooltip.*); Codex reviews.

**v2 change:** endpoints are read-only **GET**s keyed by clause_id, because the PDF.js viewer is a static page without the UI's CSRF token. The server looks the text up itself, so arbitrary text cannot be translated or synthesised. Same-origin check + signed session cookie still required.

| endpoint | returns |
|---|---|
| `GET /ui/clause/{id}` | clause text, page, bbox |
| `GET /ui/clause/{id}/explain?lang=bn\|en` | explanation, provider, machine_translated |
| `GET /ui/clause/{id}/audio?part=clause\|explanation&lang=bn\|en` | audio/wav, `X-TTS-Cache: hit\|miss`; 503 `{fallback:browser}` if the model cannot load |

Numbers are converted to spoken words before TTS (MMS drops digit characters). The original v1 text follows for reference.

---

Original v1 owner: Team A. Implementer: Team B (Codex).
Branch for this work: `codex/tooltip-voice`. Team A reviews the diff against THIS file.
Changing any shape below requires editing this file in the same PR.

## Goal

In the PDF viewer, the clause a search result points at is marked. Hovering it shows
a tooltip with: the clause text (Bangla), a plain-language explanation, and play
buttons. Audio plays ONLY on click (browsers block audio without a user gesture;
hover is not a gesture). An EN toggle shows a machine-translated explanation and
plays English audio. Bangla↔English works both ways.

## App and placement

* Live app = FastAPI, started by `run_unmochon.py`. Routes go in
  `src/unmochon_live/ui.py::install_ui` (same session/cookie protection as `/ui/query`).
  Do NOT add features to the legacy Flask `UI/app.py`.
* Viewer script: `UI/static/pdfjs/web/unmochon_tooltip.js`, loaded as an external
  file (PDF.js CSP forbids inline script), same pattern as `unmochon_autosearch.js`.
* The viewer URL produced for a result gains `&clause=<clause_id>` in the hash.
  Existing `#page=..&search=..` behaviour must keep working.

## Endpoints

### `GET /ui/clause/{clause_id}`
```json
{"clause_id": "...", "doc_id": "...", "ministry": "...", "page_pdf": 9,
 "bbox": [x0, y0, x1, y1] | null, "bbox_space": "<see note>" | null,
 "text_bn": "<indexed clause text>"}
```
404 if the id is not in the index. `text_bn` is the INDEXED text (from Chroma), never
text selected from the PDF layer — ~40% of PDFs have no usable text layer.
Note: whether Chroma metadata has bbox, and its coordinate space (PDF points vs
rendered pixels, origin), is being confirmed by `00_env_check.py`. Until confirmed,
treat bbox as possibly null and implement the fallback.

### `POST /ui/explain`
Request: `{"clause_id": "...", "question": "..." | null, "lang": "bn" | "en"}`
Response:
```json
{"clause_id": "...", "lang": "bn", "explanation": "...", "provider": "gemini|ollama|template",
 "machine_translated": false, "cached": true}
```
* `lang="en"`: explanation is produced in Bangla, then translated with the existing
  NLLB translator (`scripts/retrieval/translator.py`, model from `TRANSLATION_MODEL`);
  `machine_translated=true`. UI must show a "machine translation" label.
* If the LLM is unavailable (no key / Ollama down) → `provider="template"`, never 5xx.

### `POST /ui/tts`
Request: `{"text": "...", "lang": "bn" | "en"}` (max 1500 chars, else 413)
Response: `audio/wav` bytes. Header `X-TTS-Cache: hit|miss`.
* bn: `facebook/mms-tts-ben`; en: `facebook/mms-tts-eng` (transformers `VitsModel`, CPU).
  Model ids configurable by env `TTS_MODEL_BN`, `TTS_MODEL_EN`.
* Split long text on `।` / `.` and concatenate audio.
* Cache key: `sha256(lang|model_id|text)`; dir from env `UNMOCHON_TTS_CACHE`
  (default `data/tts_cache/`, gitignored). Model loaded lazily, once.
* If models can't load → 503 with `{"fallback":"browser"}`; the front end then uses
  `window.speechSynthesis` with `lang` `bn-BD` / `en-US`.

## Explanation provider seam (prepares the Ollama switch)

`src/unmochon_live/explanation/providers.py`:
```python
class ExplanationProvider(Protocol):
    name: str
    def explain(self, clause_text: str, extracted: dict, question: str | None) -> str: ...

def get_provider() -> ExplanationProvider  # env EXPLANATION_PROVIDER=gemini|ollama|template
```
* `GeminiProvider` wraps existing `chatbot.scripts.explainer.build_plain_explanation`.
* `TemplateProvider` = deterministic template from extracted fields (no network).
* `OllamaProvider` stub: POST `${OLLAMA_URL:-http://127.0.0.1:11434}/api/generate`,
  model from `OLLAMA_MODEL`. Stub is fine; model choice comes later.
* Explanations cached by `sha256(provider|model|clause_text|question)`.

## Front end behaviour

1. On load, if `clause` in hash → `GET /ui/clause/{id}`.
2. If `bbox` present → draw a translucent overlay on that page at bbox (scale with
   zoom; re-draw on `pagerendered` / `scalechanging`). Hover overlay → tooltip.
3. If `bbox` null → a docked side panel with the same content (no overlay).
4. Tooltip content: clause text, explanation (lazy-fetched on first hover), buttons:
   `▶ ধারা` (read clause, bn), `▶ ব্যাখ্যা` (read explanation in current lang),
   `EN/বাংলা` toggle, stop button. One audio plays at a time.
5. Works with keyboard (focusable overlay, Enter opens tooltip) — demo examiners click.

## Hard rules

* Never invent clause text. If the clause is missing → show "এই ধারাটি সূচিতে নেই".
* No audio autoplay on hover.
* No secrets in code or logs. Gemini keys stay where `explainer.py` reads them.
* No new heavy deps beyond `transformers`/`torch` (already present) and `scipy` for wav.

## Acceptance (Team A will run these when reviewing)

* `pytest tests/ui_tooltip -q` passes with FAKE provider + FAKE TTS (no network, no models):
  clause 200/404, explain bn/en (en sets machine_translated), template fallback,
  tts cache hit on second call, 413 on long text, 503 → browser fallback flag.
* Unit test for bbox → overlay rect scaling (pure JS function, test via node like
  `tests/test_renderer.cjs`).
* Manual: open a result whose clause has bbox and one without; hover, play bn,
  toggle EN, play en; confirm no audio on hover alone.
