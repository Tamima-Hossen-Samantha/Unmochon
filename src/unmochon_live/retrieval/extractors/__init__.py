 
"""Intent -> extractor registry.

Maps an intent name (as produced by intent.detect_intents) to the list
of extractor functions that answer it. Kept outside two_stage.py so the
retrieval logic doesn't need to know about individual extractors -
adding a new one is a one-file change here.
"""

from .entities import (
    extract_age,
    extract_benefit_amount,
    extract_deadline_date,
    extract_district_allocations,
    extract_document_requirements,
    extract_duration_period,
    extract_frequency,
    extract_income_limit,
    extract_office_authority,
    extract_penalty_fine,
)

EXTRACTORS_FOR_INTENT: dict[str, list] = {
    "age":                  [extract_age],
    "income_limit":         [extract_income_limit],
    "benefit_amount":       [extract_benefit_amount],
    "required_documents":   [extract_document_requirements],
    "district_allocation":  [extract_district_allocations],
    "office_authority":     [extract_office_authority],
    "deadline_date":        [extract_deadline_date],
    "frequency":            [extract_frequency],
    "duration_period":      [extract_duration_period],
    "penalty_fine":         [extract_penalty_fine],
}

__all__ = ["EXTRACTORS_FOR_INTENT"]