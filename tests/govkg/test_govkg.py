"""Smoke test the built GovKG v2: load, count by type, query."""
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
GRAPH_PATH = PROJECT_ROOT / "data" / "govkg" / "govkg.pkl"

sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from integrations.kg import (  # noqa: E402
    active_version, document_status, documents_by_ministry,
    is_superseded_by, load_graph, programs_in_ministry,
    supersession_chain,
)
from integrations.kg.schema import node_type_of  # noqa: E402


def main():
    print(f"Loading {GRAPH_PATH}")
    g = load_graph(GRAPH_PATH)
    print(f"  {g.number_of_nodes()} nodes, {g.number_of_edges()} edges\n")

    # By node type
    by_type: dict = {}
    for n in g.nodes:
        t = node_type_of(n)
        by_type[t] = by_type.get(t, 0) + 1
    print("By node type:")
    for t, c in sorted(by_type.items()):
        print(f"  {t:<20} {c}")

    # By edge type
    by_edge: dict = {}
    for _, _, d in g.edges(data=True):
        et = d.get("edge_type", "?")
        by_edge[et] = by_edge.get(et, 0) + 1
    print("\nBy edge type:")
    for t, c in sorted(by_edge.items()):
        print(f"  {t:<20} {c}")

    # Ministries with programs
    print("\nPrograms in Social Welfare (first 10):")
    for p in programs_in_ministry(g, "Social Welfare")[:10]:
        print(f"  {p}")

    # Documents issued directly (via issued_by) by SW
    print("\nDocuments issued by Social Welfare (first 5):")
    for d in documents_by_ministry(g, "Social Welfare")[:5]:
        print(f"  {d}")

    # Supersession - OAA 2013
    print("\nOAA 2013 supersession check:")
    chain = supersession_chain(g, "SocialMin_OldAgeAll_2013_00_Policy_v1.pdf")
    for node in chain:
        print(f"  {node}")
    sup = is_superseded_by(g, "SocialMin_OldAgeAll_2013_00_Policy_v1.pdf")
    if sup:
        print(f"  --> 2013 is superseded by: {sup}")
    print(f"  active version: {active_version(g, 'SocialMin_OldAgeAll_2013_00_Policy_v1.pdf')}")
    print(f"  status: {document_status(g, 'SocialMin_OldAgeAll_2013_00_Policy_v1.pdf')}")


if __name__ == "__main__":
    main()