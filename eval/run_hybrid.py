"""Compare keyword, semantic and hybrid retrieval on the same labelled questions.

    python -m eval.run_hybrid

Uses a throwaway database, so it never touches data/tiwaris.db.
"""

import json
import os
import tempfile
from collections import defaultdict
from pathlib import Path

from app import hybrid, search
from app.db import ROOT, connect
from app.seed import seed

from .run_retrieval import load_questions

K = 5


def load_products() -> list[dict]:
    return [json.loads(l) for l in (ROOT / "eval/products.jsonl").read_text(encoding="utf-8").splitlines() if l]


def report(title: str, rows: dict) -> None:
    print(f"\n{title}")
    for name, results in rows.items():
        print(f"  {name:<20}" + "  ".join(f"{sum(c) / len(results):.2f}" for c in zip(*results)))


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        os.environ["TIWARIS_DB"] = str(Path(folder) / "eval.db")
        seed()
        with connect() as conn:
            index = hybrid.Index(conn)
            wiki, first, by_type = defaultdict(list), defaultdict(list), defaultdict(list)
            for q in filter(lambda q: q.get("docs"), load_questions()):
                text = q["question"]
                ways = {"keyword": [h["doc_id"] for h in search.search_wiki(text, 50)],
                        "semantic": [d for d, _ in index.wiki_vectors.search(hybrid.embed([text])[0], 50)],
                        "hybrid": [d for d, _ in hybrid.rank_wiki(index, text)]}
                for name, ranked in ways.items():
                    ranked = list(dict.fromkeys(ranked))
                    found = [d for d in q["docs"] if d in ranked[:K]]
                    rank = next((i for i, d in enumerate(ranked, 1) if d in q["docs"]), None)
                    wiki[name].append((bool(found), len(found) / len(q["docs"]), 1 / rank if rank else 0))
            for q in load_products():
                full = hybrid.run(index, conn, q["q"])["products"]
                ways = {"keyword": [p["sku"] for p in search.search_products(conn, q["q"])["items"]],
                        "semantic": index.product_vectors.search(hybrid.embed([q["q"]])[0]),
                        "full pipeline": [p["sku"] for p in full["matches"] + full["unconfirmed"]]}
                for name, ranked in ways.items():
                    first[name].append((ranked[:1] != [] and ranked[0] in q["want"],))
                    by_type[f"{q['type']} {name}"].append((ranked[:1] != [] and ranked[0] in q["want"],))
                if ways["full pipeline"][:1] == [] or ways["full pipeline"][0] not in q["want"]:
                    print(f"miss: {q['q']!r} wanted {q['want']} got {ways['full pipeline'][:3]}")
    report(f"Wiki, {len(wiki['hybrid'])} questions: hit@{K}, recall@{K}, MRR", wiki)
    report(f"Products, {len(first['keyword'])} queries: right product first", first)
    report("Products by type", dict(sorted(by_type.items())))


if __name__ == "__main__":
    main()
