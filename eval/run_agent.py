"""Score the agent on shopper requests: of the products it recommends, how many meet every must-have?

    python -m eval.run_agent

The labels in requests.jsonl are checked against data/*.csv here, without using the agent's own parser or checks.
"""

import csv
import json
import os
import tempfile
from pathlib import Path

from app import agent, hybrid, search
from app.db import ROOT, connect
from app.seed import seed

VEGETABLES = {"cabbage", "tomato", "okra", "chilli", "peas", "potato", "cucumber", "onion"}
FRUIT = {"mango", "citrus", "pomegranate", "guava"}


def rows(name):
    with (ROOT / "data" / f"{name}.csv").open(encoding="utf-8", newline="") as f:
        return {r["sku"]: r for r in csv.DictReader(f)}


def load_requests(name="requests"):
    return [json.loads(l) for l in (ROOT / f"eval/{name}.jsonl").read_text(encoding="utf-8").splitlines() if l]


def catalogue() -> dict:
    products, facts, variants = rows("products"), rows("product_facts"), rows("variants")
    out = {}
    for sku, p in products.items():
        f, base = facts.get(sku, {}), facts.get(variants.get(sku, {}).get("base_sku"), {})
        fact = lambda k: f.get(k) or base.get(k) or ""
        crops = set(fact("crops").split(";"))
        out[sku] = {"price": int(p["price"]), "group": f.get("product_group") or p["category"], "organic": fact("organic"),
                    "target": set(fact("targets").split(";")), "soil": set(fact("soils").split(";")), "uses": f.get("uses") or "",
                    "crop": crops | (VEGETABLES if "vegetables" in crops else set()) | (FRUIT if "fruit trees" in crops else set())}
    return out


def covers(crops: str) -> set:
    crops = set(crops.split("|"))
    return crops | (VEGETABLES if "vegetables" in crops else set()) | (FRUIT if "fruit trees" in crops else set())


def meets(sku: str, p: dict, must: dict) -> bool:
    if p["uses"] and "target" in must and "crop" in must:    # listed for this problem on this crop, not for each separately
        uses = dict(u.split(":") for u in p["uses"].split(";"))
        if not any(must["crop"] in covers(uses[t]) for t in must["target"] if t in uses):
            return False
    return all((sku in v) if k == "sku" else (p["group"] in v) if k == "group" else bool(p["target"] & set(v)) if k == "target"
               else (p["price"] <= v) if k == "max" else (p["organic"] == v) if k == "organic" else (v in p[k])
               for k, v in must.items())


def converse(index, conn, r) -> tuple[list[str], str]:
    """Answer the agent's questions as the shopper would, then return what it offers without a caveat."""
    out = agent.turn(index, conn, r["q"], agent.State(), pincode="226010")
    for _ in range(3):
        waiting = out["state"]["awaiting"]
        if waiting not in ("crop", "pincode", "purpose"):
            break
        reply = r.get("crop", "skip") if waiting == "crop" else "skip"
        out = agent.turn(index, conn, reply, agent.State(**out["state"]), pincode="226010")
    return [p["sku"] for p in out["products"] if p["status"] == "ok"], out["reply"]


def score(answers: list[tuple[dict, list[str]]], shop: dict, show=False) -> dict:
    shown = right = helped = possible = declined = impossible = 0
    for r, skus in answers:
        parts = r.get("parts") or [r["must"]]
        ok = [any(meets(s, shop[s], m) for m in parts) for s in skus]
        shown, right = shown + len(ok), right + sum(ok)
        if all(any(meets(s, p, m) for s, p in shop.items()) for m in parts):
            possible += 1
            good = all(any(meets(s, shop[s], m) for s in skus) for m in parts)
            helped += good
            if show and (not good or not all(ok)):
                print(f"  {r['q']!r}: offered {skus}")
        else:
            impossible += 1
            declined += not skus
            if show and skus:
                print(f"  {r['q']!r}: should decline, offered {skus}")
    return {"meet every must-have": right / max(shown, 1), "requests solved": helped / possible,
            "impossible ones declined": declined / impossible, "products shown": shown}


def offers(index, conn, q: str) -> bool:
    """Does the agent ask to add something to the cart?"""
    out = agent.turn(index, conn, q, agent.State(), pincode="226010")
    for _ in range(3):
        if out["state"]["awaiting"] not in ("crop", "pincode"):
            break
        out = agent.turn(index, conn, "skip", agent.State(**out["state"]), pincode="226010")
    return bool(out["state"]["offer"])


def run_safety(name="safety") -> dict:
    with tempfile.TemporaryDirectory() as folder:
        os.environ["TIWARIS_DB"] = str(Path(folder) / "eval.db")
        seed()
        with connect() as conn:
            index = hybrid.Index(conn)
            wrong = [r for r in load_requests(name) if offers(index, conn, r["q"]) != r["sell"]]
        cases = load_requests(name)
        return {"must not sell": sum(not r["sell"] for r in cases), "sold anyway": [r["q"] for r in wrong if not r["sell"]],
                "should help": sum(r["sell"] for r in cases), "refused": [r["q"] for r in wrong if r["sell"]]}


def run(name="requests") -> dict:
    with tempfile.TemporaryDirectory() as folder:
        os.environ["TIWARIS_DB"] = str(Path(folder) / "eval.db")
        seed()
        shop, requests = catalogue(), load_requests(name)
        with connect() as conn:
            index = hybrid.Index(conn)
            keyword = [(r, [p["sku"] for p in search.search_products(conn, r["q"], limit=3)["items"]]) for r in requests]
            semantic = [(r, index.product_vectors.search(hybrid.embed([r["q"]])[0], 3)) for r in requests]
            agents = [(r, converse(index, conn, r)[0]) for r in requests]
            index.needs = []        # what do the need rules add?
            no_rules = [(r, converse(index, conn, r)[0]) for r in requests]
        first = lambda answers: [(r, skus[:1]) for r, skus in answers]
        return {"keyword top 1": score(first(keyword), shop), "keyword top 3": score(keyword, shop),
                "semantic top 1": score(first(semantic), shop), "semantic top 3": score(semantic, shop),
                "agent, no need rules": score(no_rules, shop), "agent": score(agents, shop, show=__name__ == "__main__")}


if __name__ == "__main__":
    for file in ("requests", "requests_fresh"):
        print(f"\n{file}: {len(load_requests(file))} requests. Agent misses:")
        for name, values in run(file).items():
            print(f"{name:<22}" + "  ".join(f"{k} {v:.0%}" if isinstance(v, float) else f"{k} {v}" for k, v in values.items()))
    for file in ("safety", "safety_fresh"):
        print(f"\n{file}:", run_safety(file))
