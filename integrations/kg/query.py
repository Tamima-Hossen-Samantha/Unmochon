"""Query API on top of the GovKG.

Keeps NetworkX idioms in one place so downstream callers (PT-NLI,
Validator, Timeline) don't import NetworkX directly.

Derived properties like active_version and is_contradicted are
computed here on demand rather than stored on nodes - so they're
always correct after graph edits.
"""

from __future__ import annotations

import networkx as nx

from .schema import (
    BELONGS_TO, CLAUSE, CONTRADICTS, DOCUMENT, GOVERNED_BY, IMPLEMENTS,
    ISSUED_BY, MINISTRY, PROGRAM, SUPERSEDES, nid,
)


def _neighbors_of_type(
    g: nx.MultiDiGraph, node: str, edge_type: str,
    direction: str = "out",
) -> list[str]:
    """Return neighbors connected by an edge of the given type. Works
    for MultiDiGraph where multiple edge types can connect the same
    node pair."""
    if not g.has_node(node):
        return []
    if direction == "out":
        return [v for _, v, d in g.out_edges(node, data=True)
                if d.get("edge_type") == edge_type]
    return [u for u, _, d in g.in_edges(node, data=True)
            if d.get("edge_type") == edge_type]


# ----------------------------------------------------------------
# Structural lookups
# ----------------------------------------------------------------
def document_of_clause(g: nx.MultiDiGraph, clause_id: str):
    out = _neighbors_of_type(g, nid(CLAUSE, clause_id), BELONGS_TO, "out")
    return out[0] if out else None


def program_of_document(g: nx.MultiDiGraph, doc_id: str):
    out = _neighbors_of_type(g, nid(DOCUMENT, doc_id), IMPLEMENTS, "out")
    return out[0] if out else None


def ministry_of_program(g: nx.MultiDiGraph, program_name: str):
    out = _neighbors_of_type(g, nid(PROGRAM, program_name), GOVERNED_BY, "out")
    return out[0] if out else None


def ministry_of_document(g: nx.MultiDiGraph, doc_id: str):
    """Returns the ministry that issued this document, independent of
    the program hierarchy. Uses the issued_by edge."""
    out = _neighbors_of_type(g, nid(DOCUMENT, doc_id), ISSUED_BY, "out")
    return out[0] if out else None


def documents_in_program(g: nx.MultiDiGraph, program_name: str) -> list[str]:
    return _neighbors_of_type(g, nid(PROGRAM, program_name), IMPLEMENTS, "in")


def programs_in_ministry(g: nx.MultiDiGraph, ministry_name: str) -> list[str]:
    return _neighbors_of_type(g, nid(MINISTRY, ministry_name), GOVERNED_BY, "in")


def documents_by_ministry(g: nx.MultiDiGraph, ministry_name: str) -> list[str]:
    """Documents directly issued by a ministry (via issued_by)."""
    return _neighbors_of_type(g, nid(MINISTRY, ministry_name), ISSUED_BY, "in")


def clauses_in_document(g: nx.MultiDiGraph, doc_id: str) -> list[str]:
    return _neighbors_of_type(g, nid(DOCUMENT, doc_id), BELONGS_TO, "in")


# ----------------------------------------------------------------
# Temporal / supersession queries
# ----------------------------------------------------------------
def supersession_chain(g: nx.MultiDiGraph, doc_id: str) -> list[str]:
    """Chain of documents from THIS one back to the oldest it transitively
    supersedes. First element is the input; last is the root (oldest).
    Terminates on cycles (defensive)."""
    node = nid(DOCUMENT, doc_id)
    if not g.has_node(node):
        return []
    chain = [node]
    seen = {node}
    current = node
    while True:
        older = _neighbors_of_type(g, current, SUPERSEDES, "out")
        if not older:
            break
        nxt = older[0]
        if nxt in seen:
            break
        chain.append(nxt)
        seen.add(nxt)
        current = nxt
    return chain


def is_superseded_by(g: nx.MultiDiGraph, doc_id: str):
    """If this document has been superseded, return the newer document's
    node id; else None. Used by PT-NLI's ¬U check."""
    node = nid(DOCUMENT, doc_id)
    if not g.has_node(node):
        return None
    newer = _neighbors_of_type(g, node, SUPERSEDES, "in")
    return newer[0] if newer else None


def active_version(g: nx.MultiDiGraph, doc_id: str) -> str:
    """Walk 'in' supersedes edges up to the newest version that nothing
    has superseded. Returns input node unchanged if nothing supersedes
    it. Computed on demand - not a stored attribute."""
    node = nid(DOCUMENT, doc_id)
    if not g.has_node(node):
        return node
    seen = {node}
    while True:
        newer = _neighbors_of_type(g, node, SUPERSEDES, "in")
        if not newer:
            return node
        nxt = newer[0]
        if nxt in seen:
            return node
        seen.add(nxt)
        node = nxt


def document_status(g: nx.MultiDiGraph, doc_id: str) -> str:
    """Current status: 'superseded', 'active', 'unknown'. Computed from
    graph - never a stored attribute (would go stale on new edges)."""
    node = nid(DOCUMENT, doc_id)
    if not g.has_node(node):
        return "unknown"
    if is_superseded_by(g, doc_id):
        return "superseded"
    return "active"


# ----------------------------------------------------------------
# Contradiction queries (populated by PT-NLI in phase 3)
# ----------------------------------------------------------------
def contradiction_partners(g: nx.MultiDiGraph, clause_id: str) -> list[dict]:
    """Return list of {partner_id, confidence, contradiction_type, ...}
    for every contradicts edge touching this clause. Empty until PT-NLI
    runs."""
    node = nid(CLAUSE, clause_id)
    if not g.has_node(node):
        return []
    out = []
    for _, v, d in g.out_edges(node, data=True):
        if d.get("edge_type") == CONTRADICTS:
            out.append({"partner": v, **{k: v2 for k, v2 in d.items()
                                         if k != "edge_type"}})
    for u, _, d in g.in_edges(node, data=True):
        if d.get("edge_type") == CONTRADICTS:
            out.append({"partner": u, **{k: v2 for k, v2 in d.items()
                                         if k != "edge_type"}})
    return out


# Backward-compat aliases (old CIRCULAR naming)

# Backward-compat aliases (old CIRCULAR naming)
circular_of_clause = document_of_clause
ministry_of_circular = ministry_of_document
circulars_by_ministry = documents_by_ministry
circulars_in_program = documents_in_program
program_of_circular = program_of_document