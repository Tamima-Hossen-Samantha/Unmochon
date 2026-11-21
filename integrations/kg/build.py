"""Construct the GovKG from ChromaDB metadata.

Reads every clause's metadata (which the Excel metadata merge already
populated with program_name, ministry, is_update and updates_which_doc)
and builds a NetworkX DiGraph.

Nothing in here needs a model, GPU, or internet. Runs in ~30 seconds
against the 14,906-clause corpus. Rebuild cheaply any time the
underlying metadata changes.
"""

from __future__ import annotations

import re
from collections import Counter

import chromadb
import networkx as nx

from .schema import (
    BELONGS_TO, CIRCULAR, CLAUSE, GOVERNED_BY, IMPLEMENTS,
    MINISTRY, PROGRAM, SUPERSEDES, nid,
)


def _norm_doc_id(s: str) -> str:
    """Normalize a doc_id for supersession lookup. Mirrors the metadata
    merger's norm_doc_id so updates_which_doc values from the Excel can
    resolve to actual corpus doc_ids."""
    s = (s or "").strip()
    if s.lower().endswith(".pdf"):
        s = s[:-4]
    return re.sub(r"\s+", " ", s).lower()


def _pull_all_metadata(collection) -> list[dict]:
    """Walk the collection in pages pulling only metadata + IDs.
    Pulling everything at once has crashed before on this hardware."""
    total = collection.count()
    out = []
    offset, page = 0, 2000
    while offset < total:
        got = collection.get(limit=page, offset=offset, include=["metadatas"])
        for cid, meta in zip(got["ids"], got["metadatas"]):
            if not meta:
                continue
            meta = dict(meta)
            meta["_clause_id"] = cid
            out.append(meta)
        offset += page
    return out


def _add_structural(g: nx.DiGraph, metas: list[dict]) -> dict:
    """Add Ministry, Program, Circular, Clause nodes and the three
    structural edges (belongs_to, implements, governed_by)."""
    counts: Counter = Counter()

    # Build a lookup of normalized circular -> original doc_id so
    # supersedes edges below can resolve updates_which_doc references
    # against whatever casing/spacing variants the corpus actually uses.
    doc_id_by_norm: dict[str, str] = {}

    for m in metas:
        clause_id = m["_clause_id"]
        doc_id = m.get("doc_id", "") or ""
        ministry = m.get("ministry", "") or ""
        program = m.get("program_name", "") or ""

        if not doc_id:
            continue
        doc_id_by_norm.setdefault(_norm_doc_id(doc_id), doc_id)

        # Clause node (minimal attrs; full text stays in Chroma)
        clause_node = nid(CLAUSE, clause_id)
        if not g.has_node(clause_node):
            g.add_node(
                clause_node,
                node_type=CLAUSE,
                doc_id=doc_id,
                page_number=m.get("page_number", 0),
                ministry=ministry,
                is_table=m.get("is_table", False),
            )
            counts["clause_nodes"] += 1

        # Circular node (one per unique doc_id)
        circ_node = nid(CIRCULAR, doc_id)
        if not g.has_node(circ_node):
            g.add_node(
                circ_node,
                node_type=CIRCULAR,
                doc_id=doc_id,
                circular_date=m.get("circular_date_excel") or m.get("circular_date", ""),
                doc_type=m.get("doc_type", ""),
                source_url=m.get("source_url", ""),
                ministry=ministry,
                program=program,
                is_update=bool(m.get("is_update", False)),
            )
            counts["circular_nodes"] += 1
        g.add_edge(clause_node, circ_node, edge_type=BELONGS_TO)

        # Program node (optional - only when program_name is present)
        if program:
            prog_node = nid(PROGRAM, program)
            if not g.has_node(prog_node):
                g.add_node(prog_node, node_type=PROGRAM, name=program,
                           ministry=ministry)
                counts["program_nodes"] += 1
            if not g.has_edge(circ_node, prog_node):
                g.add_edge(circ_node, prog_node, edge_type=IMPLEMENTS)
                counts["implements_edges"] += 1

            # Ministry node + governed_by (only when we have a program
            # to govern; standalone ministries without programs are rare
            # and uninformative).
            if ministry:
                min_node = nid(MINISTRY, ministry)
                if not g.has_node(min_node):
                    g.add_node(min_node, node_type=MINISTRY, name=ministry)
                    counts["ministry_nodes"] += 1
                if not g.has_edge(prog_node, min_node):
                    g.add_edge(prog_node, min_node, edge_type=GOVERNED_BY)
                    counts["governed_by_edges"] += 1

    counts["belongs_to_edges"] = counts["clause_nodes"]
    counts["_doc_id_by_norm"] = len(doc_id_by_norm)
    return {"counts": counts, "doc_id_by_norm": doc_id_by_norm}


def _add_supersedes(
    g: nx.DiGraph, metas: list[dict], doc_id_by_norm: dict[str, str],
) -> dict:
    """Add supersedes edges from is_update + updates_which_doc metadata.

    Each Circular with is_update=True points (via updates_which_doc) to
    the older Circular it supersedes. Direction convention: newer ->
    older, so a supersedes b means "a is the newer version of b".
    """
    counts: Counter = Counter()
    seen_pairs: set = set()

    # Collect one supersession hint per circular - the metadata rows are
    # repeated per clause, so dedupe before adding edges.
    hints: dict[str, str] = {}
    for m in metas:
        if not m.get("is_update"):
            continue
        new_doc = m.get("doc_id", "")
        old_doc_raw = (m.get("updates_which_doc") or "").strip()
        if not (new_doc and old_doc_raw):
            continue
        if old_doc_raw.lower() in {"-----", "-", "n/a", "none", ""}:
            continue
        hints[new_doc] = old_doc_raw

    for new_doc, old_doc_raw in hints.items():
        old_norm = _norm_doc_id(old_doc_raw)
        resolved_old = doc_id_by_norm.get(old_norm)

        # Substring fallback - Excel sometimes stores a shorter prefix
        # than the actual indexed doc_id.
        if resolved_old is None and old_norm:
            for k, v in doc_id_by_norm.items():
                if old_norm in k or k in old_norm:
                    resolved_old = v
                    break

        if resolved_old is None:
            counts["unresolved"] += 1
            continue
        if resolved_old == new_doc:
            counts["self_edges_skipped"] += 1
            continue

        new_node = nid(CIRCULAR, new_doc)
        old_node = nid(CIRCULAR, resolved_old)
        pair = (new_node, old_node)
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        if not g.has_node(new_node) or not g.has_node(old_node):
            counts["missing_node_skipped"] += 1
            continue
        g.add_edge(new_node, old_node, edge_type=SUPERSEDES)
        counts["supersedes_edges"] += 1

    return {"counts": counts}


def build_graph(chroma_path: str, collection_name: str) -> dict:
    """Open the ChromaDB collection and construct the full graph.
    Returns a dict with the graph and build stats."""
    client = chromadb.PersistentClient(path=chroma_path)
    collection = client.get_collection(collection_name)
    metas = _pull_all_metadata(collection)
    print(f"  pulled {len(metas)} clause metadatas")

    g = nx.DiGraph()
    structural = _add_structural(g, metas)
    print("  structural nodes/edges added")

    supersedes = _add_supersedes(g, metas, structural["doc_id_by_norm"])
    print("  supersedes edges added")

    stats = {
        "total_nodes": g.number_of_nodes(),
        "total_edges": g.number_of_edges(),
        "structural": dict(structural["counts"]),
        "supersedes": dict(supersedes["counts"]),
    }
    return {"graph": g, "stats": stats}