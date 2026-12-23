"""Measure retrieval: does the right document appear in the top k results?

    python -m eval.run_retrieval

To measure your own retriever, replace `retrieve` with a function that returns doc ids, best first.
"""

import json
from collections import defaultdict

from app.db import ROOT
from app.search import search_wiki

K = 5


def retrieve(question: str) -> list[str]:
    """Doc ids, best first, with repeated sections of one document merged."""
    return list(dict.fromkeys(hit["doc_id"] for hit in search_wiki(question, limit=50)))


def load_questions() -> list[dict]:
    lines = (ROOT / "eval" / "questions.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line]


def main() -> None:
    scores = defaultdict(list)
    for q in load_questions():
        if not q.get("docs"):
            continue
        ranked = retrieve(q["question"])
        found = [d for d in q["docs"] if d in ranked[:K]]
        rank = next((i for i, d in enumerate(ranked, 1) if d in q["docs"]), None)
        result = (bool(found), len(found) / len(q["docs"]), 1 / rank if rank else 0)
        scores[q["type"]].append(result)
        scores["ALL"].append(result)
        if len(found) < len(q["docs"]):
            print(f"{q['id']} wanted {q['docs']} got {ranked[:K]}")
    print(f"\n{'type':<14}{'n':>4}{f'hit@{K}':>8}{f'recall@{K}':>10}{'MRR':>7}")
    for kind, rows in sorted(scores.items(), key=lambda kv: kv[0] == "ALL"):
        hit, recall, mrr = (sum(col) / len(rows) for col in zip(*rows))
        print(f"{kind:<14}{len(rows):>4}{hit:>8.2f}{recall:>10.2f}{mrr:>7.2f}")


if __name__ == "__main__":
    main()
