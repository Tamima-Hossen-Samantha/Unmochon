"""Build the GovKG from the current ChromaDB collection.

Run with:
    python -m integrations.kg

Reads ChromaDB path from .env, builds the graph, prints stats, and
writes govkg.pkl + govkg.json to data/govkg/.
"""
import json
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

from scripts.chromadb_build import config  # noqa: E402
from integrations.kg import build_graph, save_graph  # noqa: E402

OUT_DIR = PROJECT_ROOT / "data" / "govkg"


def main():
    print("Building GovKG\n")
    print(f"ChromaDB:   {config.CHROMADB_DIR}")
    print(f"Collection: {config.COLLECTION_NAME}")

    result = build_graph(str(config.CHROMADB_DIR), config.COLLECTION_NAME)
    g = result["graph"]
    stats = result["stats"]

    print("\nBuild stats:")
    print(json.dumps(stats, ensure_ascii=False, indent=2))

    print("\nSaving ...")
    paths = save_graph(g, OUT_DIR)
    print(f"  pickle: {paths['pickle']}")
    print(f"  json:   {paths['json']}")
    print(f"\nTotal: {g.number_of_nodes()} nodes, {g.number_of_edges()} edges")


if __name__ == "__main__":
    main()