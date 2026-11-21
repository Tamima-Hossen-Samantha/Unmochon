"""Unmochon PT-NLI shared comparison contract — v2.

Fixes from ChatGPT review 2026-11-20:
- write_record() derives and enforces decision/decision_reason from s/t/u.
  Rejects records whose explicit decision contradicts the derived value.
- Trivalent normalized via to_trivalent(): accepts bool, str, None.
  Wire format is lowercase strings "true"/"false"/"unknown".
- Retrieval provenance is a list of RetrievalProvenance entries (a pair
  surfaced by multiple lanes keeps all entries, pre-dedup information).
- Annotator labels moved OUT of ComparisonRecord into AnnotationRecord
  and AdjudicatedRecord so model and human labels never mix in one file.
- Draft IDs produced by make_draft_id() for consistent hashing.

2026-11-21: added RetrievalProvenance.query_clause_id (direction of retrieval),
optional + default None, so B1 directional provenance survives consolidation.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional, Literal, List, Union
from datetime import datetime
import hashlib
import json


Trivalent = Literal["true", "false", "unknown"]
Action = Literal["replace", "repeal", "amend", "saving", "transitional_exception"]
EvidenceSearchStatus = Literal["complete", "partial", "incomplete", "ocr_poor", "not_attempted"]
RetrievalLane = Literal["dense", "bm25", "hybrid_rrf", "reference_jump", "draft_input"]


# ---------- normalization ----------

def to_trivalent(v: Union[bool, str, None]) -> Trivalent:
    """Accept bool, str, None. Return canonical lowercase string."""
    if v is True:
        return "true"
    if v is False:
        return "false"
    if v is None:
        return "unknown"
    if isinstance(v, str):
        low = v.strip().lower()
        if low in ("true", "false", "unknown"):
            return low  # type: ignore[return-value]
        if low in ("yes", "y", "1"):
            return "true"
        if low in ("no", "n", "0"):
            return "false"
        if low in ("", "none", "null", "n/a", "na", "?"):
            return "unknown"
    raise ValueError(f"Cannot normalize {v!r} to trivalent")


# ---------- dataclasses ----------

@dataclass
class SourceAnchor:
    doc_id: str
    page_pdf: Optional[int] = None
    page_printed: Optional[int] = None
    bbox: Optional[List[float]] = None
    clause_id: Optional[str] = None
    section: Optional[str] = None


@dataclass
class Applicability:
    program: Optional[str] = None
    applicant_group: Optional[str] = None
    geography: Optional[str] = None
    procedure_step: Optional[str] = None
    effective_dates: Optional[str] = None


@dataclass
class SupersessionEvidence:
    action: Optional[Action] = None
    target: Optional[str] = None
    authority: Optional[str] = None
    scope: Optional[str] = None
    effective_date: Optional[str] = None
    evidence_text: Optional[str] = None
    evidence_source: Optional[SourceAnchor] = None
    evidence_search_status: Optional[EvidenceSearchStatus] = None


@dataclass
class SideRecord:
    anchor: SourceAnchor
    original_text: str
    applicability: Applicability = field(default_factory=Applicability)


@dataclass
class RetrievalProvenance:
    lane: RetrievalLane
    rank: int
    score: float
    budget_k: Optional[int] = None          # the K that was used for this lane
    query_clause_id: Optional[str] = None   # NEW — which side issued this retrieval (direction)


@dataclass
class ComparisonRecord:
    """Model-produced comparison. No annotator fields — those live in AnnotationRecord."""
    record_id: str
    pipeline_version: str
    created: str

    side_a: SideRecord
    side_b: SideRecord

    # Semantic conflict S
    s_score_forward: Optional[float] = None
    s_score_reverse: Optional[float] = None
    s_model_forward: Optional[str] = None
    s_model_reverse: Optional[str] = None
    s_input_truncated_forward: bool = False
    s_input_truncated_reverse: bool = False
    s_result: Trivalent = "unknown"

    # Temporal overlap T
    t_result: Trivalent = "unknown"
    t_evidence_search_status: Optional[EvidenceSearchStatus] = None
    t_notes: Optional[str] = None

    # Supersession U
    u_result: Trivalent = "unknown"
    u_supersession_evidence: List[SupersessionEvidence] = field(default_factory=list)
    u_evidence_search_status: Optional[EvidenceSearchStatus] = None

    # Derived (enforced on write)
    decision: Trivalent = "unknown"
    decision_reason: Optional[str] = None

    # Retrieval provenance — list so we keep every lane that surfaced this pair
    retrieval_provenance: List[RetrievalProvenance] = field(default_factory=list)


@dataclass
class AnnotationRecord:
    """One annotator's labels for a ComparisonRecord. Multiple allowed per record_id."""
    record_id: str
    annotator_id: str
    annotated_at: str
    s_label: Trivalent = "unknown"
    t_label: Trivalent = "unknown"
    u_label: Trivalent = "unknown"
    decision_label: Trivalent = "unknown"
    notes: Optional[str] = None


@dataclass
class AdjudicatedRecord:
    """Gold-standard label after adjudication across annotators."""
    record_id: str
    adjudicated_at: str
    s_label: Trivalent
    t_label: Trivalent
    u_label: Trivalent
    decision_label: Trivalent
    adjudicator_id: Optional[str] = None
    source_annotator_ids: List[str] = field(default_factory=list)
    notes: Optional[str] = None


# ---------- decision rule ----------

def derive_decision(s_result: Trivalent, t_result: Trivalent, u_result: Trivalent) -> tuple[Trivalent, str]:
    """Three-valued rule:
    - false if S=false OR T=false OR U=true
    - true if S=true AND T=true AND U=false
    - unknown otherwise
    """
    s = to_trivalent(s_result)
    t = to_trivalent(t_result)
    u = to_trivalent(u_result)
    if s == "false":
        return "false", "s_false"
    if t == "false":
        return "false", "t_false"
    if u == "true":
        return "false", "u_true_supersession_applies"
    if s == "true" and t == "true" and u == "false":
        return "true", "s_t_true_no_supersession"
    return "unknown", f"indeterminate(s={s},t={t},u={u})"


# ---------- helpers ----------

def now_iso() -> str:
    return datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


def make_draft_id(draft_text: str, pipeline_version: str) -> str:
    """Stable draft ID based on content + pipeline version."""
    h = hashlib.sha256(f"{pipeline_version}|{draft_text}".encode("utf-8")).hexdigest()
    return f"DRAFT_{h[:16]}"


def _normalize_record(record: ComparisonRecord) -> ComparisonRecord:
    """Normalize trivalent fields and enforce decision derivation."""
    record.s_result = to_trivalent(record.s_result)
    record.t_result = to_trivalent(record.t_result)
    record.u_result = to_trivalent(record.u_result)

    derived, reason = derive_decision(record.s_result, record.t_result, record.u_result)

    # If caller set an explicit decision that contradicts derivation, reject.
    if record.decision != "unknown" and to_trivalent(record.decision) != derived:
        raise ValueError(
            f"Record {record.record_id}: explicit decision={record.decision!r} contradicts "
            f"derived={derived!r} from (s={record.s_result}, t={record.t_result}, u={record.u_result})"
        )

    record.decision = derived
    record.decision_reason = reason
    return record


def write_record(record: ComparisonRecord, path: str) -> None:
    """Append one record as JSONL. Enforces decision derivation."""
    record = _normalize_record(record)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(asdict(record), ensure_ascii=False) + "\n")


def _rehydrate_anchor(d: Optional[dict]) -> Optional[SourceAnchor]:
    return SourceAnchor(**d) if d else None


def _rehydrate_side(d: dict) -> SideRecord:
    return SideRecord(
        anchor=SourceAnchor(**d["anchor"]),
        original_text=d["original_text"],
        applicability=Applicability(**d["applicability"]),
    )


def _rehydrate_evidence(items: list) -> List[SupersessionEvidence]:
    return [
        SupersessionEvidence(
            action=e.get("action"),
            target=e.get("target"),
            authority=e.get("authority"),
            scope=e.get("scope"),
            effective_date=e.get("effective_date"),
            evidence_text=e.get("evidence_text"),
            evidence_source=_rehydrate_anchor(e.get("evidence_source")),
            evidence_search_status=e.get("evidence_search_status"),
        )
        for e in items
    ]


def load_records(path: str) -> List[ComparisonRecord]:
    out: List[ComparisonRecord] = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            d["side_a"] = _rehydrate_side(d["side_a"])
            d["side_b"] = _rehydrate_side(d["side_b"])
            d["u_supersession_evidence"] = _rehydrate_evidence(d.get("u_supersession_evidence", []))
            d["retrieval_provenance"] = [RetrievalProvenance(**p) for p in d.get("retrieval_provenance", [])]
            for k in ("s_result", "t_result", "u_result", "decision"):
                if k in d:
                    d[k] = to_trivalent(d[k])
            out.append(ComparisonRecord(**d))
    return out