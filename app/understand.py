"""Turn a shopper's sentence into conditions that can be checked. Rules only, no LLM.

An LLM could replace `parse`. The checks in hybrid.py would not change.
"""

import re
from datetime import date, timedelta

from .policy import CATEGORIES

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

# The shopper's word -> product groups. A group is one of the seven farm-input groups, or else the category.
GROUPS = {
    **{c: {c} for c in CATEGORIES if c not in ("crop-protection", "grains-pulses", "fresh-produce", "livestock-feed")},
    "insecticide": {"insecticides"}, "insecticides": {"insecticides"}, "keetnashak": {"insecticides", "pesticides"},
    "pesticide": {"insecticides", "pesticides"}, "pesticides": {"insecticides", "pesticides"},
    "crop protection": {"insecticides", "pesticides", "traps-covers"},
    "fungicide": {"pesticides"}, "fungicides": {"pesticides"},
    "manure": {"manure"}, "manures": {"manure"}, "compost": {"manure"}, "khad": {"manure", "fertilisers"},
    "fertiliser": {"fertilisers"}, "fertilizer": {"fertilisers"}, "fertilizers": {"fertilisers"},
    "organic fertiliser": {"fertilisers", "manure"}, "organic fertilizer": {"fertilisers", "manure"},
    "water retention": {"water-retention"}, "water-retention": {"water-retention"},
    "moisture retention": {"water-retention"}, "hold water": {"water-retention"}, "retain water": {"water-retention"},
    "retain moisture": {"water-retention"}, "hold moisture": {"water-retention"}, "mulch": {"water-retention"},
    "soil conditioner": {"soil-conditioners"}, "soil conditioners": {"soil-conditioners"},
    "trap": {"traps-covers"}, "traps": {"traps-covers"}, "net": {"traps-covers"}, "netting": {"traps-covers"},
    "seed": {"seeds"}, "tool": {"tools"}, "livestock feed": {"livestock-feed"}, "cattle feed": {"livestock-feed"},
}
# The shopper's word -> any one of these values must be among the product's targets.
TARGETS = {
    "whitefly": {"whitefly"}, "whiteflies": {"whitefly"}, "aphid": {"aphid"}, "aphids": {"aphid"},
    "mealybug": {"mealybug"}, "mealybugs": {"mealybug"}, "caterpillar": {"caterpillar"},
    "caterpillars": {"caterpillar"}, "sundi": {"caterpillar"}, "illi": {"caterpillar"}, "termite": {"termite"},
    "termites": {"termite"}, "deemak": {"termite"}, "white grub": {"white grub"}, "white grubs": {"white grub"},
    "pod borer": {"pod borer"}, "bollworm": {"pink bollworm", "pod borer"}, "pink bollworm": {"pink bollworm"},
    "scale insect": {"scale insect"}, "scale insects": {"scale insect"}, "thrips": {"thrips"},
    "fruit fly": {"fruit fly"}, "fruit flies": {"fruit fly"}, "mites": {"mites"},
    "powdery mildew": {"powdery mildew"}, "leaf spot": {"leaf spot"}, "early blight": {"early blight"},
    "sheath blight": {"sheath blight"}, "blight": {"early blight", "sheath blight"}, "blast": {"blast"},
    "root rot": {"root rot"}, "wilt": {"wilt"}, "nematode": {"root-knot nematode"},
    "nematodes": {"root-knot nematode"}, "snail": {"snails"}, "snails": {"snails"}, "slugs": {"slugs"},
    "birds": {"birds"}, "parrots": {"birds"}, "weeds": {"weeds"}, "kharpatwar": {"weeds"},
    "drought": {"drought", "dry soil"}, "dry soil": {"dry soil"}, "evaporation": {"evaporation"},
    **{f"{n} deficiency": {f"{n} deficiency"} for n in ("zinc", "boron", "magnesium", "calcium")},
    **{word: {f"low {n}"} for n, names in {"potassium": "potash potassium", "nitrogen": "nitrogen",
                                           "phosphorus": "phosphorus phosphate"}.items() for word in names.split()},
}
SOILS = {"sandy soil": "sandy", "sandy": "sandy", "retli mitti": "sandy", "clay soil": "clay", "acidic soil": "acidic",
         "acidic": "acidic", "sodic soil": "sodic", "sodic": "sodic", "alkaline soil": "sodic", "usar": "sodic"}
CROPS = {name: crop for crop, names in {
    "cabbage": "cabbage", "tomato": "tomato tomatoes tamatar", "okra": "okra bhindi", "cotton": "cotton kapas",
    "sugarcane": "sugarcane ganna", "groundnut": "groundnut groundnuts", "grapes": "grapes grape vineyard",
    "pomegranate": "pomegranate anar", "chickpea": "chickpea chickpeas chana", "pigeon pea": "arhar",
    "mango": "mango mangoes", "citrus": "citrus lemon", "guava": "guava", "paddy": "paddy rice dhan",
    "chilli": "chilli chillies chili mirch", "peas": "peas", "potato": "potato potatoes aloo",
    "cucumber": "cucumber", "wheat": "wheat gehu", "maize": "maize corn", "mustard": "mustard sarson",
    "soybean": "soybean soyabean", "watermelon": "watermelon", "onion": "onion onions pyaz", "sorghum": "sorghum jowar",
    "vegetables": "vegetables vegetable", "flowers": "flowers", "nursery": "nursery",
}.items() for name in names.split()} | {"pigeon pea": "pigeon pea", "fruit trees": "fruit trees"}
STATUSES = {"on the way": "shipped", "in transit": "shipped", "shipped": "shipped", "packed": "packed",
            "delivered": "delivered", "cancelled": "cancelled"}
PHRASES = sorted({*GROUPS, *TARGETS, *SOILS, *CROPS, *STATUSES, "organic", "chemical free", "chemical-free"},
                 key=len, reverse=True)
# "White fly" -> "whitefly" and "leafspot" -> "leaf spot"
SPACING = {f"{w[:i]} {w[i:]}": w for w in {*TARGETS, *CROPS} if " " not in w and len(w) >= 7 for i in range(3, len(w) - 2)}
SPACING |= {p.replace(" ", ""): p for p in TARGETS if " " in p}
SPACING = {k: v for k, v in SPACING.items() if k not in PHRASES}
SPACED = re.compile(r"\b(?:" + "|".join(sorted(map(re.escape, SPACING), key=len, reverse=True)) + r")\b")
# Real words that must never be "corrected" into a product word, such as dying -> drying.
REAL_WORDS = set("""black blacks brown curling curled dead died dies disease drink drinking drooping dying falling harvest harvesting
holes leaves plant plants rotting sick spots spotted spray stems tomorrow turning waiting white wilting yellow""".split())
# Words that carry no condition, so there is nothing to report when they go unchecked.
FILLER = set("""a am an all also and any are as at be between buy by can crop crops deliver delivered delivery do does everywhere field find
for from get getting give going good have help how i in is it just ka ke keep ki dawa land less like looking me my need needed now of on or our out over please
problem product products rupees show soil some something than turning that the their them these this to too under use used using want
hello please thank thanks we what when where which while will with within without would you your""".split())

MONEY = r"(?:₹|rs\.?|inr)?\s*(\d[\d,]*)(?![\d,:])\s*(k\b)?"
NOT_MONEY = r"(?!\s*(?:days?|hours?|weeks?|km|kg|g\b|l\b|litres?|ft|mm|acres?|%))"
DAY = rf"(?:this\s+)?({'|'.join(DAYS)}|tomorrow)\b"
# "I don't need organic" drops the condition. "Not organic" rules organic out.
OPTIONAL = r"\b(?:(?:do|does)(?:n't|\s+not)\s+(?:need|have)|need\s+not|no\s+need|not\s+necessarily)"
EXCLUDE = r"\b(?:(?:do|does)(?:n't|\s+not)\s+want|not|no|non|without)"
LINK = r"(?:\s+(?:a|an|any|it|for|to|be|that|the))*[\s-]+"


def one_edit(a: str, b: str) -> bool:
    """True if one insert, delete, substitution or swap turns a into b."""
    if abs(len(a) - len(b)) > 1:
        return False
    i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return (a[i + 1:] == b[i:] or a[i:] == b[i + 1:] or a[i + 1:] == b[i + 1:]
            or (a[i:i + 2] == b[i:i + 2][::-1] and a[i + 2:] == b[i + 2:]))


def correct(word: str, vocab: set[str], known: set[str]) -> str:
    """Fix a word nobody here has written, if exactly one product word is one letter away."""
    if len(word) < 5 or word in known or word in FILLER:
        return word
    close = [v for v in vocab if one_edit(word, v) and (len(word) > 5 or len(v) != len(word))]
    return close[0] if len(close) == 1 else word


def says(words: str, text: str) -> set[str]:
    """The words of the text that fit "a|b*"."""
    options = [o for o in words.split("|") if o]
    return {w for w in re.findall(r"[a-z]+", text) for o in options if w == o or (o[-1] == "*" and w.startswith(o[:-1]))}


def need_words(rule: dict, text: str) -> set[str] | None:
    """The shopper's words that meet a need rule. ";" means and, "|" means or, and a final "*" matches any ending."""
    used = set()
    for options in rule["words"].split(";"):
        if not (hits := says(options, text)):
            return None
        used |= hits
    return used


def parse(query: str, today: date, vocab: set[str] = frozenset(), known: set[str] = frozenset(),
          needs: list[dict] = ()) -> dict:
    """`vocab` holds the words a typo may be corrected to; `known` holds words that are not typos."""
    text = " ".join(query.lower().replace("’", "'").split())
    plan = {"skus": [], "orders": [], "groups": set(), "targets": [], "crops": [], "soils": [], "statuses": set(),
            "needs": [], "blocked": [], "fixes": [], "unchecked": []}

    def take(pattern):
        nonlocal text
        m = re.search(pattern, text)
        if m:
            text = f"{text[:m.start()]} {text[m.end():]}"
        return m

    def rupees(number, k):
        return int(number.replace(",", "")) * (1000 if k else 1)

    # Anything shaped like a product code is one, so a mistyped code is "not found" and never a word search.
    while m := take(r"\b([a-z]{2,4}-[a-z]{2,4}-\d{1,6})\b"):
        plan["skus"].append(m[1].upper())
    while m := take(r"\b(ta-\d{4,})\b"):
        plan["orders"].append(m[1].upper())
    if m := take(r"\b(?:pin\s*code|pin|to|at)\s*:?\s*([1-9]\d{5})\b"):
        plan["pincode"] = m[1]
    text = SPACED.sub(lambda m: SPACING[m[0]], text)
    # Days before prices, or "under 3 days" becomes a budget of ₹3.
    if m := take(r"(?:\b(?:deliver\w*|arriv\w*)\s+)?\b(?:within|in under|in less than|under|less than|in)\s+(\d{1,2})\s*days?\b"):
        plan["deliver_by"] = today + timedelta(int(m[1]))
    if m := take(rf"(?:deliver\w*|arriv\w*)?\s*\b(by|before)\s+{DAY}"):
        days = 1 if m[2] == "tomorrow" else (DAYS.index(m[2]) - today.weekday()) % 7 or 7
        plan["deliver_by"] = today + timedelta(days - (m[1] == "before"))
    if m := take(rf"\b(?:between|from)\s*{MONEY}\s*(?:and|to|-)\s*{MONEY}{NOT_MONEY}"):
        plan["min_price"], plan["max_price"] = rupees(m[1], m[2] or m[4]), rupees(m[3], m[4])
    if m := (take(rf"\b(?:under|below|less than|up to|max|budget(?:\s+(?:of|is))?)\s*{MONEY}{NOT_MONEY}")
             or take(rf"{MONEY}\s*or\s+(?:less|below|under)\b")):
        plan["max_price"] = rupees(m[1], m[2])
    if m := take(rf"\b(?:above|over|more than|at least|min)\s*{MONEY}{NOT_MONEY}"):
        plan["min_price"] = rupees(m[1], m[2])

    if take(r"\b(?:cheapest|cheap|lowest price|low cost|sasta)\b"):
        plan["prefer"] = "cheapest"      # a wish to rank by, not a condition to filter on

    phrase_words = {w for p in PHRASES for w in p.split()}
    phrase_words |= {o for r in needs for part in r["words"].split(";") for o in part.split("|")}

    def fix(m):
        right = correct(m[0], vocab, known | phrase_words | REAL_WORDS)
        if right != m[0]:
            plan["fixes"].append((m[0], right))
        return right
    text = re.sub(r"[a-z]+", fix, text)

    rest, crops = text, []
    for phrase in PHRASES:
        m = re.search(rf"(?:(?:({OPTIONAL})|({EXCLUDE})){LINK}|(?<![\w-])){re.escape(phrase)}(?![\w-])", rest)
        if not m:
            continue
        lead = rest[:m.start()]
        rest = f"{lead} | {rest[m.end():]}"
        if m[1]:                          # not needed, so it must not steer the ranking either
            text = text.replace(m[0], " ")
        elif phrase in ("organic", "chemical free", "chemical-free"):
            plan["organic"] = "no" if m[2] else "yes"
        elif m[2]:
            plan["unchecked"].append(f"not {phrase}")
        elif phrase in GROUPS:
            plan["groups"] |= GROUPS[phrase]
            if phrase.startswith("organic"):
                plan["organic"] = "yes"
        elif phrase in TARGETS:
            plan["targets"].append((phrase, TARGETS[phrase]))
            plan["named_problem"] = True
        elif phrase in SOILS:
            plan["soils"].append(SOILS[phrase])
        elif phrase in STATUSES:
            plan["statuses"].add(STATUSES[phrase])
        else:
            crops.append((phrase, bool(re.search(r"\b(?:for|in|on|my|our)\s+(?:the\s+|my\s+|our\s+)?$", lead))))
    explained = set()
    for rule in needs:
        if used := need_words(rule, text):
            if says(rule["unless"], text):      # black at the end of a leaf is not blossom end rot
                plan["blocked"].append(rule["id"])
                continue
            explained |= used
            accepted = set(rule["value"].split("|"))
            plan["needs"].append({"id": rule["id"], "note": rule["note"], "means": sorted(accepted)})
            if rule["feature"] == "group":
                plan["groups"] |= accepted
            elif rule["feature"] == "soil":
                plan["soils"] += sorted(accepted - set(plan["soils"]))
            elif not any(accepted & seen for _, seen in plan["targets"]):
                plan["targets"].append((" or ".join(sorted(accepted)), accepted))
    # "Wheat" alone may be a search for the grain. "For wheat" or "wheat seed" names the crop to be treated or sown.
    for phrase, stated in crops:
        if stated or plan["groups"] or plan["targets"]:
            plan["crops"].append(CROPS[phrase])
    plan["text"] = " ".join(text.split())
    named = {phrase for phrase, _ in crops}
    for negated, word in re.findall(rf"({EXCLUDE}{LINK})?([^\W_]+)", rest):
        if word not in FILLER and word not in named and word not in explained:
            plan["unchecked"].append(f"not {word}" if negated else word)
    plan["unchecked"] = list(dict.fromkeys(plan["unchecked"]))
    return plan
