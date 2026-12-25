"""Adapter for the original UI/app.py pipeline, without replacing its algorithms."""
import asyncio
import threading
import os
from .schemas import Evidence, RagResult

_EN_SHORT = set("a an and are as at be by do for from if in is it no not of on or per the to up we who".split())


def looks_garbled(e):
    """True for chunks the OCR pipeline flagged (needs_review / quality_score < 0.5) or whose text is
    full of OCR debris: short Latin fragments ("wis sy sn") and mixed-script tokens."""
    m = e.metadata or {}
    if str(m.get('needs_review')).lower() == 'true':
        return True
    try:
        if float(m.get('quality_score', 1)) < 0.5:
            return True
    except (TypeError, ValueError):
        pass
    import re
    tokens = re.findall(r"[A-Za-z\u0980-\u09ff]+", e.text or "")
    if len(tokens) < 8:
        return False
    # junk: short lowercase Latin bits (acronyms like DIS, G2P are fine) or mixed-script tokens
    junk = sum(1 for t in tokens if (t.isascii() and t.islower() and len(t) <= 4 and t not in _EN_SHORT)
               or (re.search(r"[A-Za-z]", t) and re.search(r"[\u0980-\u09ff]", t)))
    english_doc = sum(t.isascii() for t in tokens) > 0.7 * len(tokens)
    return not english_doc and junk / len(tokens) > 0.12


class OriginalBackend:
    def __init__(self, settings, retriever=None, translator=None):
        os.environ.setdefault("UNMOCHON_HOME", str(settings.root))
        from UI import app as original
        original.initialize(retriever, translator)
        self.original = original
        self.lock = threading.Lock()

    def _search(self, question, top_k):
        # Original model objects and Gemini SDK key selection have mutable state.
        with self.lock:
            data = self.original.search_question(question, return_k=top_k)
            evidence = []
            for row in data['results']:
                if row.get('confidence_tier') == 'out_of_scope' or not row.get('clause_text'):
                    continue
                metadata = row.get('metadata', {})
                docmeta = row.get('document_metadata', {})
                evidence.append(Evidence(
                    id=row['clause_id'], text=row['clause_text'], source_kind='corpus_clause',
                    title=row['display_name'], source_url=row.get('source_url') or metadata.get('source_url') or None,
                    document_id=row['doc_id'], page=row['page'], ministry=row['ministry'],
                    published_at=metadata.get('circular_date') or docmeta.get('date_display'),
                    viewer_url=row.get('viewer_url'), confidence_tier=row['confidence_tier'],
                    extracted=row['extracted'], explanation=row.get('explanation'), bbox=row.get('bbox'),
                    metadata=metadata, document_metadata=docmeta))
            # drop OCR garbage below the top result (pipeline quality flags + junk-token ratio)
            evidence = evidence[:1] + [e for e in evidence[1:] if not looks_garbled(e)]
            sufficient = bool(evidence and any(e.confidence_tier in {'high', 'medium'} for e in evidence))
            return RagResult(backend='original_hybrid_two_stage', evidence=evidence, sufficient=sufficient,
                reason=data.get('note', ''), translated=data.get('translated'), intents=data['intents'],
                ministry=data.get('ministry'), conflicts=data.get('conflicts', []),
                original_results=data['results'])

    async def search(self, question, top_k):
        return await asyncio.to_thread(self._search, question, top_k)
