"""A rule-based shopping agent. No LLM.

Each turn: understand -> ask for what is missing -> search -> check -> relax one condition if nothing fits -> explain ->
wait for approval. It can suggest adding to the cart. It cannot place an order.

The caller keeps `State` and sends it back. Nothing in it is trusted: every product is checked again on every turn.
"""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from . import hybrid, safety, search
from .orders import delivery_area, now_ist
from .understand import CROPS, FILLER

Short = Annotated[str, Field(max_length=300)]
YES = r"(?:yes|yep|ok|okay|sure|haan|add it|add them|add both|go ahead)\b(?:[ ,]*(?:please|add (?:it|them|both)|go ahead))?[.! ]*"
NO = r"(?:no|nope|nahi|no thanks|not now)[.! ]*"
SKIP = r"(?:skip|any|any crop|none|not sure|no idea|i? ?don'?t know)[.! ]*"
# Policy topic -> the wiki page that owns it
POLICY = {r"returns?": "KB-019", r"refunds?": "KB-020", r"cancel\w*": "KB-018", r"warranty": "KB-009", r"coupons?": "KB-023",
          r"cash on delivery|cod|payment methods?": "KB-022", r"shipping fees?|delivery (?:fees?|charges?)": "KB-016",
          r"delivery zones?": "KB-017", r"kisan points|loyalty": "KB-024", r"credit account": "KB-026",
          r"minimum order": "KB-015"}
DOSE = r"\b(?:dose|dosage|dilut\w*|how much .*\b(?:spray|mix|apply|use)|how many (?:ml|grams?) )"
SHIPMENT = r"\b(?:where(?: is|'s) my|track|my (?:order|parcel|shipment|delivery)|on the way|in transit)\b"
ASK_CROP = {"insecticides", "pesticides", "fertilisers", "seeds"}
RELAX = {"max_price": "raise the budget", "deliver_by": "wait longer", "organic": "accept a product that is not organic",
         "min_price": "go below your minimum price"}


class State(BaseModel):
    model_config = ConfigDict(extra="forbid")
    turns: list[Short] = Field(default_factory=list, max_length=12)
    awaiting: Literal["crop", "pincode", "purpose", "approval"] | None = None
    asked: list[Literal["crop", "pincode", "purpose"]] = Field(default_factory=list, max_length=3)
    crop: Annotated[str, Field(max_length=40)] | None = None
    offer: dict[Annotated[str, Field(max_length=20)], int] = Field(default_factory=dict, max_length=4)  # sku -> price shown


def merge(plans: list[dict]) -> dict:
    """Later turns refine earlier ones: "under 800" replaces "under 500", a new crop replaces the old one."""
    result = plans[0]
    for plan in plans[1:]:
        for key, value in plan.items():
            if key == "text":
                result["text"] = f"{result['text']} {value}".strip()
            elif key == "crops":
                result["crops"] = value or result["crops"]
            elif isinstance(value, set):
                result[key] = result[key] | value
            elif isinstance(value, list):
                result[key] = result[key] + [v for v in value if v not in result[key]]
            else:
                result[key] = value
    return result


def named(conn, plan: dict) -> list[str]:
    """Products asked for by name. "Seaweed for grapes" names seaweed; grapes is a condition."""
    crop_words = {w for w, crop in CROPS.items() if crop in plan["crops"]}
    text = " ".join(w for w in re.findall(r"[a-z]+", plan["text"]) if w not in crop_words)
    if found := hybrid.keyword_products(conn, text):
        return found
    words = [w for w in text.split() if w not in FILLER | hybrid.SHIPMENT_WORDS and len(w) > 2]
    if not words:
        return []
    match = "name : (" + " OR ".join(f'"{w}"' for w in words) + ")"
    return [r[0] for r in conn.execute(
        "SELECT sku FROM product_fts WHERE product_fts MATCH ? ORDER BY rank LIMIT 20", (match,))]


def prefer(good, maybe, test, reason):
    """If some matches state a detail the shopper gave, keep those and mark the others as not confirmed."""
    said_so = [p for p in good if test(p)]
    if not said_so:
        return good, maybe, False
    rest = [{**p, "status": "unknown", "reasons": [reason]} for p in good if p not in said_so]
    return said_so, rest + maybe, True


def names_product(conn, plan: dict) -> bool:
    """The request says what kind of product it is about, so a search has something firm to hold on to."""
    return bool(plan["groups"] or plan["targets"] or plan["skus"] or plan["soils"]
                or named(conn, plan))


def split(index, conn, text: str, today) -> list[dict]:
    """"Manure and a bird net" is two searches. "Aphids and whitefly" is one."""
    whole, parts = index.parse(text, today), re.split(r"\s+(?:and|also|plus|&)\s+", text.lower())
    if not 1 < len(parts) <= 3 or whole["skus"]:
        return [whole]
    plans = [index.parse(p, today) for p in parts]
    by_group = all(p["groups"] for p in plans) and not set.intersection(*(p["groups"] for p in plans))
    mixed = all(p["groups"] or hybrid.keyword_products(conn, p["text"]) for p in plans) \
        and not hybrid.keyword_products(conn, whole["text"]) and not any(p["targets"] for p in plans)
    if not (by_group or mixed):
        return [whole]
    for plan in plans:         # a price or date said once applies to each item
        for key in ("max_price", "min_price", "deliver_by", "pincode", "organic", "prefer"):
            if key in whole:
                plan.setdefault(key, whole[key])
    return plans


def relax(found: dict) -> tuple[str, dict] | None:
    """The one condition that, if dropped, lets the closest product through."""
    for code in RELAX:
        close = [p for p in found["near_misses"] if p["failed"] == [code] and len(p["reasons"]) == 1]
        if close:
            return code, min(close, key=lambda p: (p["price"] if code != "deliver_by" else p["arrives"]))
    return None


def rupees(n: int) -> str:
    return f"₹{n:,}"


def describe(product: dict, plan: dict) -> str:
    """The conditions this product met. Only called for a product that passed the check."""
    if product["paired"] and plan["targets"] and plan["crops"]:
        met = [f"it is listed for {p} on {c}" for p, _ in plan["targets"] for c in plan["crops"]]
    else:
        met = [f"it is listed for {p}" for p, _ in plan["targets"]] + [f"it is listed for {c}" for c in plan["crops"]]
    met += [f"it suits {s} soil" for s in plan["soils"]]
    if "organic" in plan:
        met.append("it is organic" if plan["organic"] == "yes" else "it is not organic")
    if "max_price" in plan:
        met.append(f"it is within {rupees(plan['max_price'])}")
    if product["arrives"]:
        met.append(f"it arrives by {product['arrives']}")
    return f"{product['name']} ({product['unit']}, {rupees(product['price'])})" + (f": {', '.join(met)}." if met else ".")


def turn(index, conn, message: str, state: State, customer_id=None, pincode=None, now=None) -> dict:
    now, today = now or now_ist(), (now or now_ist()).date()
    said, state, steps = message.strip().lower().replace("’", "'"), state.model_copy(deep=True), []
    awaiting, state.awaiting = state.awaiting, None

    def step(name, detail):
        steps.append({"technique": name, "detail": detail, "why": ""})

    def answer(reply, options=(), products=(), **extra):
        return {"reply": reply, "options": list(options), "products": list(products), "steps": steps,
                "state": state.model_dump(), "add_to_cart": [], "goes_with": [], "warnings": [], "shipments": [],
                "wiki": [], **extra}

    def ask(slot, question, options=()):
        state.awaiting = slot
        state.asked.append(slot)
        step("Ask", f"{slot} is missing")
        return answer(question, options)

    # Approval: check again, because price and stock may have changed since the offer.
    if awaiting == "approval" and re.fullmatch(YES, said):
        area = delivery_area(pincode) if pincode else None
        ready, changed = [], []
        for sku, shown in state.offer.items():
            if sku not in index.products:
                continue
            live = hybrid.offer(conn, index.products[sku], area, now)
            item = {"sku": sku, "name": index.products[sku]["name"], **live}
            if live["price"] != shown or not live["in_stock"] or live["deliverable"] is False:
                changed.append(item)
            else:
                ready.append(item)
        step("Check again", f"price and stock of {len(state.offer)} product(s)")
        state = State()
        if changed or not ready:
            return answer("The price, stock or delivery has changed since I showed it, so I added nothing. Please ask again.")
        tips = hybrid.advice(index, conn, [p["sku"] for p in ready], area, now)
        step("Ontology", f"{len(tips['goes_with'])} product(s) go with this")
        return answer(f"Added to your cart: {', '.join(p['name'] for p in ready)}. Nothing is ordered until you check the "
                      "total and place the order yourself.", add_to_cart=ready, **tips)
    if awaiting == "approval" and re.fullmatch(NO, said):
        state.offer = {}
        return answer("No problem, I added nothing. Tell me what to change, such as the budget or the crop.")

    # Safety first: these never lead to an offer.
    if safety.about_a_person(said):
        step("Stop", "a person could be harmed")
        state = State()
        return answer(safety.PERSON_REPLY, wiki=wiki_answer(index, "safe use exposed feels unwell", "KB-008"))

    # Questions that are not about finding a product
    if re.search(DOSE, said):
        step("Route", "dose question, answered by a fixed safety rule")
        state = State()
        return answer("I can't give doses. Follow the dilution and waiting period on the product label.",
                      wiki=wiki_answer(index, "safe use label dilution", "KB-008"))
    if re.search(SHIPMENT, said) or re.search(r"\bta-\d{4,}\b", said):
        step("Route", "shipment question")
        state = State()
        if not customer_id:
            return answer("Choose a customer first. I only show a customer their own shipments.")
        plan = index.parse(said, today)
        found = hybrid.find_shipments(index, conn, plan, hybrid.embed([plan["text"] or said])[0], customer_id)[:3]
        step("Live check", "order status from SQLite")
        return answer("Here is what I found." if found else "I found no matching shipment for this customer.", shipments=found)
    page = next((d for topic, d in POLICY.items() if re.search(rf"\b(?:{topic})\b", said)), None)
    if page:
        step("Route", "policy question, answered from the wiki")
        state = State()
        return answer("This is what our wiki says.", wiki=wiki_answer(index, said, page))

    # Understand: is this an answer, a refinement or a new request?
    plan = index.parse(said, today)
    fresh = names_product(conn, plan)
    if awaiting == "crop":
        crop = next((CROPS[w] for w in sorted(CROPS, key=len, reverse=True) if re.search(rf"\b{re.escape(w)}\b", said)), None)
        if crop or (len(said.split()) <= 3 and not plan["groups"] and not plan["targets"] and not re.fullmatch(SKIP, said)):
            state.crop, fresh = crop or said.removeprefix("for ")[:40], False
        elif re.fullmatch(SKIP, said):
            fresh, said = False, ""
    elif awaiting == "pincode":
        if m := re.search(r"\b[1-9]\d{5}\b", said):
            fresh, said = False, f"pincode {m[0]}"
        elif re.fullmatch(SKIP, said):
            fresh, said = False, ""
    elif awaiting == "purpose" and re.fullmatch(SKIP, said):
        state = State()
        return answer(safety.EXPERT_REPLY)
    elif awaiting == "purpose" and not fresh:
        state.turns = []
    refines = any(k in plan for k in ("max_price", "min_price", "organic", "deliver_by", "pincode", "prefer")) or plan["crops"]
    if fresh or not state.turns or (awaiting is None and not refines) or (awaiting == "approval" and not refines):
        keep = [a for a in state.asked if a == "purpose"] if awaiting == "purpose" else []
        state = State(turns=[said], asked=keep, crop=state.crop if awaiting == "purpose" and not plan["crops"] else None)
    elif said:
        state.turns = (state.turns + [said])[-12:]
    state.offer = {}
    if not state.turns or not state.turns[0]:
        return ask("purpose", "What do you need, or what problem are you trying to solve?")

    first = split(index, conn, state.turns[0], today)
    later = [index.parse(t, today) for t in state.turns[1:]]
    plans = [merge([p, *map(dict, later)]) for p in first]
    for plan in plans:
        if state.crop:
            plan["crops"] = [state.crop]
            plan["unchecked"] = [w for w in plan["unchecked"] if w not in state.crop.split()]
    if len(plans) > 1:
        step("Plan", f"split into {len(plans)} searches")
    for plan in plans:
        for wrong, right in plan["fixes"]:
            step("Fuzzy match", f"{wrong} → {right}")
        for need in plan["needs"]:
            step("Ontology", f"need {need['id']} → {' or '.join(need['means'])}")
        parts = sorted(plan["groups"]) + [p for p, _ in plan["targets"]] + plan["crops"] + [f"{s} soil" for s in plan["soils"]]
        parts += [f"{k.replace('_', ' ')} {plan[k]}" for k in ("organic", "max_price", "min_price", "deliver_by") if k in plan]
        step("Understand", ", ".join(parts) or "no firm condition")

    text = " ".join(state.turns)
    if any(safety.unclear(plan, text) for plan in plans):
        step("Stop", "the cause is not clear, so nothing is offered")
        state.crop = next((c for plan in plans for c in plan["crops"]), None)
        if "purpose" in state.asked:
            return answer(f"{safety.UNCLEAR_REPLY} {safety.EXPERT_REPLY}")
        return ask("purpose", f"{safety.UNCLEAR_REPLY} Do you know which pest, disease or shortage it is?",
                   ["Aphids", "Leaf spot", "Early blight", "Not sure"])
    if missing := hybrid.not_found(index, {"skus": [s for plan in plans for s in plan["skus"]]}):
        step("Exact match", "product code not found")
        state = State()
        return answer(missing)

    place = plans[0].get("pincode") or pincode
    area = delivery_area(place) if place else None
    if "deliver_by" in plans[0] and not area and "pincode" not in state.asked:
        return ask("pincode", "Which pincode should it be delivered to?", ["Skip"])

    if len(plans) == 1 and not names_product(conn, plans[0]) and "purpose" not in state.asked:
        return ask("purpose", "I'm not sure what you need. Is it for a pest, a disease, plant food, dry soil or something else?",
                   ["Insects", "Plant disease", "Manure", "Fertiliser", "Dry soil"])

    replies, cards, offers = [], [], {}
    for plan in plans:
        firm = names_product(conn, plan)
        vector = hybrid.embed([plan["text"] or state.turns[0]])[0]
        by_name = None if plan["groups"] or plan["targets"] else named(conn, plan)
        found = hybrid.find_products(index, conn, plan, vector, area, now, lambda t, d, w: step(t, d), by_name)
        good, maybe = found["matches"], found["unconfirmed"]
        step("Check", f"{len(good)} match, {len(maybe)} not confirmed, {len(found['near_misses'])} ruled out")
        if not firm:            # similar wording alone is not evidence that a product meets the need
            good, maybe = [], (good + maybe)[:3]
        elif not (plan["groups"] or plan["targets"] or plan["skus"] or plan["soils"]):
            good, maybe = [p for p in good if p["sku"] in by_name], [p for p in maybe if p["sku"] in by_name]
            found["near_misses"] = [p for p in found["near_misses"] if p["sku"] in by_name]
        if safety.near_harvest(text) and any(p["group"] in safety.SPRAYS for p in good + maybe + found["near_misses"]):
            step("Stop", "a spray was asked for close to harvest")
            state = State()
            return answer(safety.HARVEST_REPLY, wiki=wiki_answer(index, "safe use waiting period label", "KB-008"))
        if size := re.search(r"\b(\d+)\s*(kg|g|ml|litre|m)\b", plan["text"]):
            unit = f"{size[1]} {size[2]}"
            good, maybe, stated = prefer(good, maybe, lambda p: p["unit"].startswith(unit + " "), f"not a {unit} pack")
            if stated:
                plan["unchecked"] = [w for w in plan["unchecked"] if w not in size.groups()]
        # A word no rule covers can still be settled by a product's own text.
        for word in [w for w in plan["unchecked"] if " " not in w and w not in FILLER]:
            says = hybrid.mentions(conn, word)
            good, maybe, stated = prefer(good, maybe, lambda p: p["sku"] in says, f"{word} not stated")
            if stated:
                plan["unchecked"] = [w for w in plan["unchecked"] if w != word]
        # Not understood: a leftover word may be the one that matters ("feel sick", "cut tomorrow"), so do not sell on a guess.
        loose = [w for w in plan["unchecked"] if w not in FILLER]
        by_name_only = not (plan["groups"] or plan["targets"] or plan["skus"] or plan["soils"])
        risky = [w for w in loose if not (plan["targets"] and w in safety.FARM_TALK)]
        about_crop = safety.PLANT.search(text) or any(w in CROPS for w in text.split())
        if risky and good and (good[0]["group"] in safety.SPRAYS or (by_name_only and about_crop)):
            step("Stop", f"not understood: {', '.join(risky)}")
            state = State()
            return answer(f"I did not understand: {', '.join(risky)}. That could change the answer, so I won't offer a product on "
                          "a guess. Please tell me just the pest, disease or product, and the crop.")
        groups = {p["group"] for p in good + maybe}
        if (len(plans) == 1 and not plan["crops"] and not plan["skus"] and not plan["soils"] and "crop" not in state.asked
                and groups & ASK_CROP and len(good) > 1 and (plan["targets"] or plan["groups"])):
            crops = sorted({c for p in good for c in hybrid.crops_for(index.products[p["sku"]], plan)})
            return ask("crop", "Which crop is it for?", [*[c.capitalize() for c in crops[:5]], "Skip"])

        lines = [f"I read \"{wrong}\" as \"{right}\"." for wrong, right in plan["fixes"]]
        lines += [n["note"] for n in plan["needs"] if n["note"]]
        if good:
            best = good[0]
            lines.append(("My pick is " if len(good) > 1 else "One product fits: ") + describe(best, plan))
            packs = [p for p in good[1:] if best["model"] and p["model"] == best["model"]]
            if packs:
                lines.append("Also sold as " + ", ".join(f"{p['unit']} for {rupees(p['price'])}" for p in packs) + ".")
            offers[best["sku"]] = best["price"]
            cards += good[:3]
        elif firm and (option := relax(found)):
            code, close = option
            step("Relax", f"{code.replace('_', ' ')} is the only condition in the way")
            lines.append(f"Nothing meets every condition. If you {RELAX[code]}, {close['name']} at {rupees(close['price'])} "
                         f"meets the rest ({close['reasons'][0]}).")
            offers[close["sku"]] = close["price"]
            cards.append(close)
        elif maybe:
            lines.append("I can't confirm any product for this. The closest are below, with what I could not check.")
            cards += maybe[:3]
        else:
            lines.append("We have nothing that I can match to this.")
        if loose and (good or maybe):
            lines.append(f"I did not check: {', '.join(loose)}.")
        replies.append(" ".join(lines))
    if offers:
        state.awaiting, state.offer = "approval", offers
        items = " and ".join(index.products[s]["name"] for s in offers)
        if any(index.products[s]["group"] in safety.SPRAYS for s in offers):
            replies.append(safety.WAITING_NOTE)
        replies.append(f"Shall I add {items} to your cart?")
        step("Approval", "waiting for a yes before touching the cart")
    return answer("\n\n".join(replies), ["Yes", "No"] if offers else [], cards)


def wiki_answer(index, question: str, page: str) -> list[dict]:
    """The two sections of the page that best fit the question."""
    title = search.load_wiki()[page]["title"]
    ranked = [h for d, h in hybrid.rank_wiki(index, question) if d == page] or [h for d, h in index.sections if d == page]
    return [{"doc_id": page, "title": title, "heading": h, "text": index.sections[page, h]} for h in ranked[:2]]
