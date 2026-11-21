"""Build the BM25 sparse index from the ChromaDB corpus.

Reads documents straight out of ChromaDB rather than re-reading JSONL -
guarantees BM25 and dense see exactly the same corpus. If they were
built from separate sources they could drift, and RRF would fuse
mismatched documents.

Saves to a pickle so the API does not spend time tokenising 15k
documents on every startup.

Writes integrity markers into the payload (chroma version, corpus
size, embed model) so a future runtime can detect a mismatch and fail
loud instead of segfaulting silently like our old index did.
"""
import pickle
import time
from datetime import datetime, timezone

import chromadb
from rank_bm25 import BM25Okapi

from scripts.chromadb_build import config
from unmochon_live.retrieval.shared import to_ascii_digits
from unmochon_live.retrieval.tokenize_bn import tokenize


def load_documents():
    """Pull every document and its id out of ChromaDB, in pages.

    Reading all 15k at once has crashed before on this machine, so
    this walks through in chunks.
    """
    client = chromadb.PersistentClient(path=config.CHROMADB_DIR)
    collection = client.get_collection(config.COLLECTION_NAME)

    total = collection.count()
    print(f"collection holds {total} items")

    ids, docs = [], []
    offset, page = 0, 2000

    while offset < total:
        got = collection.get(limit=page, offset=offset,
                             include=["documents"])
        if not got["ids"]:
            break
        ids.extend(got["ids"])
        docs.extend(got["documents"])
        offset += page
        print(f"  read {offset} / {total}")

    return ids, docs


def build():
    print("Building BM25 index\n")

    ids, docs = load_documents()
    if not docs:
        print("No documents found. Build ChromaDB first.")
        return

    print(f"\ntokenising {len(docs)} documents ...")
    start = time.time()
    # Normalize Bengali numerals to ASCII before tokenising so "৬০০"
    # and "600" collapse to the same BM25 token - matches what the
    # query-time tokenizer does in hybrid.py.
    tokenized = [tokenize(to_ascii_digits(d)) for d in docs]

    empty = sum(1 for t in tokenized if not t)
    if empty:
        print(f"  warning: {empty} documents produced no tokens")

    print(f"  done in {time.time() - start:.1f}s")

    print("fitting BM25 ...")
    bm25 = BM25Okapi(tokenized)

    # Payload: BM25 model + id mapping + integrity markers. The markers
    # let a future load check whether the pickle was built against the
    # current Chroma version + embedding model, so we fail loud on
    # mismatch rather than returning subtly wrong results.
    payload = {
        "bm25": bm25,
        "ids": ids,
        "built_at": datetime.now(timezone.utc).isoformat(),
        "corpus_size": len(ids),
        "chroma_version": chromadb.__version__,
        "embed_model": config.EMBED_MODEL,
        "collection": config.COLLECTION_NAME,
    }

    with open(config.BM25_INDEX_PATH, "wb") as f:
        pickle.dump(payload, f)

    print(f"\nDone. Saved to: {config.BM25_INDEX_PATH}")
    print(f"Documents indexed: {len(ids)}")
    print(f"Chroma: {chromadb.__version__} | Model: {config.EMBED_MODEL}")


if __name__ == "__main__":
    build()