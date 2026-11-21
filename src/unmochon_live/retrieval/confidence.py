"""Confidence-gated answer presentation.

Three tiers decide how an extracted answer is shown to the user:
  high   -> answer directly, extractive-sentence framing
  medium -> answer, but flagged as uncertain
  low    -> do NOT guess. Show the raw clause and say so.

This is the safety layer on top of raw extractor output - low-confidence
regex matches must never be presented as a confirmed fact.
"""

CONFIDENCE_HIGH = 0.85
CONFIDENCE_MEDIUM = 0.60


def decide_tier(confidence_score: float) -> str:
    if confidence_score >= CONFIDENCE_HIGH:
        return "high"
    if confidence_score >= CONFIDENCE_MEDIUM:
        return "medium"
    return "low"


def build_response(
    clause_text: str,
    doc_id: str,
    page: int,
    source_url: str,
    confidence_score: float,
    extracted_sentence: str | None = None,
) -> dict:
    """Assemble the final answer dict shown to the user.

    Returns separate fields (doc_id, page, source_url, quoted_text) in
    addition to the formatted answer string, so downstream code like
    explanation.py can build its own phrasing without reparsing text.
    """
    tier = decide_tier(confidence_score)
    citation = f"{doc_id}, page {page}"
    if source_url:
        citation += f" ({source_url})"
    quoted_text = extracted_sentence if extracted_sentence else clause_text[:400]

    base: dict = {
        "tier": tier,
        "confidence": confidence_score,
        "doc_id": doc_id,
        "page": page,
        "source_url": source_url,
        "quoted_text": quoted_text,
    }

    if tier == "high" and extracted_sentence:
        base["answer"] = f"According to {citation}:\n\n\"{extracted_sentence}\""
    elif tier == "medium" and extracted_sentence:
        base["answer"] = (
            f"According to {citation}, this appears to be the relevant "
            f"provision (please verify):\n\n\"{extracted_sentence}\""
        )
    else:
        base["answer"] = (
            f"A relevant clause was found in {citation}, but a specific "
            f"answer could not be confidently extracted. Full clause "
            f"text:\n\n\"{clause_text[:400]}\""
        )

    return base