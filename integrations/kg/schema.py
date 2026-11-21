"""Node and edge type constants for the Unmochon GovKG.

Node IDs are always namespaced with a type prefix ("ministry:Agriculture")
so the graph is self-describing - you can tell what a node is from its
ID alone.

All edge types are declared here, even ones populated in later phases,
so schema stability is locked today. Adding new populators is a build.py
change, never a schema change.

Phase 1 (v1 - built from metadata):
  nodes: Ministry, Program, Document, Clause
  edges: belongs_to, implements, governed_by, issued_by, supersedes

Phase 2 (built from text analysis / enrichment):
  nodes: BeneficiaryGroup, PolicyConcept
  edges: amends, references, targets, eligible_for, addresses,
         supersedes_clause, amends_clause

Phase 3 (populated by PT-NLI / semantic analysis):
  edges: contradicts, cross_ministry_link, benefit_compatibility

Reserved (built only if clause-level section structure is reliable):
  nodes: Section
  edges: part_of
"""

# ----------------------------------------------------------------
# Node types
# ----------------------------------------------------------------
MINISTRY = "ministry"
PROGRAM = "program"
DOCUMENT = "document"
CIRCULAR = DOCUMENT  # backward-compat alias        # renamed from CIRCULAR - covers circulars,
                               # policies, gazettes, orders, guidelines,
                               # annual reports, implementation manuals
CLAUSE = "clause"
SECTION = "section"            # reserved, not built unless needed
BENEFICIARY_GROUP = "beneficiary_group"   # phase 2
POLICY_CONCEPT = "policy_concept"         # phase 2

NODE_TYPES = {
    MINISTRY, PROGRAM, DOCUMENT, CLAUSE,
    SECTION, BENEFICIARY_GROUP, POLICY_CONCEPT,
}


# ----------------------------------------------------------------
# Edge types
# ----------------------------------------------------------------
# Structural (phase 1, axiomatic from metadata)
BELONGS_TO = "belongs_to"       # clause -> document
IMPLEMENTS = "implements"       # document -> program
GOVERNED_BY = "governed_by"     # program -> ministry
ISSUED_BY = "issued_by"         # document -> ministry  (independent of
                                # program hierarchy; a document can be
                                # issued by a ministry different from
                                # the one that owns its program)

# Temporal / evolution (phase 1 partial, phase 2 enriched)
SUPERSEDES = "supersedes"              # document -> older document
AMENDS = "amends"                      # document -> older document
SUPERSEDES_CLAUSE = "supersedes_clause"   # clause -> clause
AMENDS_CLAUSE = "amends_clause"           # clause -> clause

# Semantic (phase 2)
REFERENCES = "references"       # clause/document -> clause/document
TARGETS = "targets"             # program -> beneficiary_group
ELIGIBLE_FOR = "eligible_for"   # clause -> beneficiary_group
ADDRESSES = "addresses"         # clause -> policy_concept

# Reasoning (phase 3, from PT-NLI)
CONTRADICTS = "contradicts"                    # clause <-> clause
CROSS_MINISTRY_LINK = "cross_ministry_link"    # clause <-> clause
BENEFIT_COMPATIBILITY = "benefit_compatibility"  # program <-> program

# Reserved
PART_OF = "part_of"             # clause -> section (only if Section built)

EDGE_TYPES = {
    BELONGS_TO, IMPLEMENTS, GOVERNED_BY, ISSUED_BY,
    SUPERSEDES, AMENDS, SUPERSEDES_CLAUSE, AMENDS_CLAUSE,
    REFERENCES, TARGETS, ELIGIBLE_FOR, ADDRESSES,
    CONTRADICTS, CROSS_MINISTRY_LINK, BENEFIT_COMPATIBILITY,
    PART_OF,
}

# Which edge types are axiomatic (no provenance needed) vs inferred
# (need source/confidence/evidence). Used by validators later.
STRUCTURAL_EDGES = {BELONGS_TO, IMPLEMENTS, GOVERNED_BY, ISSUED_BY}
INFERRED_EDGES = EDGE_TYPES - STRUCTURAL_EDGES


# ----------------------------------------------------------------
# Provenance convention for INFERRED edges
# ----------------------------------------------------------------
# Every inferred edge MUST carry these attributes. Structural edges can
# skip them. This exists so a paper reviewer can audit every claim the
# graph makes about which document supersedes which.
#
# Required:
#   source               "metadata" | "text_analysis" | "manual" | "ptnli"
#   confidence           float 0-1
#   extraction_method    short string (e.g. "excel_merge", "regex_v1",
#                        "xlmr_nli_v1")
#   verification_status  "unverified" | "verified" | "rejected"
#
# Optional:
#   evidence_text        the supporting excerpt, if any
#   evidence_clause_ids  list of clause IDs this evidence came from
#   effective_from       ISO date when this relationship takes effect
#   scope                for supersedes/amends: "full_document" |
#                        "partial_scope" | "unknown"

PROVENANCE_SOURCES = {"metadata", "text_analysis", "manual", "ptnli"}
VERIFICATION_STATUSES = {"unverified", "verified", "rejected"}


# ----------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------
def nid(node_type: str, key: str) -> str:
    """Typed node ID. Always namespaced so 'Social Welfare' as a
    ministry never collides with 'Social Welfare' as a program name."""
    return f"{node_type}:{key}"


def node_type_of(node_id: str) -> str:
    return node_id.split(":", 1)[0] if ":" in node_id else ""


def node_key_of(node_id: str) -> str:
    return node_id.split(":", 1)[1] if ":" in node_id else node_id