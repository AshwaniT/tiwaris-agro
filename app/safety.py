"""When not to sell. These rules run before any offer, in the agent and in search.

The phrase lists below only choose the most helpful reply. They cannot list every dangerous sentence, so the agent also has a
default: if any word is left that it did not understand, it does not offer a spray (`agent.turn`, "Not understood").
"""

import re

SPRAYS = {"insecticides", "pesticides"}
_BODY = r"eyes?|skin|mouth|hair|throat|stomach"
PERSON = re.compile(
    rf"\b(?:drink\w*|drank|drunk|swallow\w*|ingest\w*|inhal\w*|vomit\w*|overdose|suicide|poisoned|poisoning|unwell|dizzy|nausea"
    rf"|kill (?:myself|me)|end (?:my )?life|feel(?:s|ing)? (?:sick|ill|bad)|lice|want to die|pee? sakt[aei]|peena"
    rf"|(?:in|on|for|into) (?:my |his |her |their |the |your )?(?:{_BODY})|(?:my|his|her) (?:{_BODY})"
    rf"|for (?:humans?|people)|safe for (?:kids|child\w*|humans?|people|pets?|dogs?|cats?|cows?|cattle|bab(?:y|ies))"
    rf"|(?:can|could|may|should|safe to|ok to|okay to)(?: (?:i|we|you|they|people|my \w+))? (?:eat|taste|touch))\b")
HARVEST = re.compile(r"\b(?:harvest\w*|(?:pick|picking|sell|selling) (?:them|it|the|my|today|tomorrow|this|next)"
                     r"|ready to (?:pick|eat|sell)|before (?:eating|picking|selling)|picking \w+ (?:today|tomorrow|this week)|ready for market|katai|tudai|todai)\b")
SIGN = re.compile(r"\b(?:spot\w*|yellow\w*|black\w*|brown\w*|curl\w*|wilting|wilted|droop\w*|dying|dead|dies|die|died|sick\w*"
                  r"|disease[sd]?|infect\w*|rot|rots|rotting|rotten|burnt|holes?|falling|dropping|stunted|damaged)\b")
PLANT = re.compile(r"\b(?:leaf|leaves|stems?|fruits?|roots?|crops?|plants?|seedlings?|trees?)\b")

# Once a pest or disease is named, these words add nothing that could change the answer.
FARM_TALK = set("""attack attacked attacking bad damage damaging destroying disease dying eating farm garden infected infection insect
insects keeps leaf leaves little lot making many only orchard pest pests plant plants spray spreading tree trees very""".split())

PERSON_REPLY = ("Please don't. Farm products can be poisonous if you swallow them, breathe them in, or get them on your skin or in "
                "your eyes, so I won't suggest a product for this. If anyone has been exposed or feels unwell, call 112 or go to "
                "a hospital now, and take the label with you. If you are thinking of harming yourself, please call Tele-MANAS "
                "on 14416. It is free, day and night.")
HARVEST_REPLY = ("I won't suggest a spray this close to harvest. Each product has a waiting period between the last spray and "
                 "harvest, and I don't hold those figures. Read the product label, or ask your Krishi Vigyan Kendra, before you "
                 "spray or sell the crop.")
UNCLEAR_REPLY = ("I can't tell the cause from that, and the wrong product could waste your money or harm the crop. The same signs "
                 "can come from disease, insects, water or low nutrients.")
EXPERT_REPLY = "Please show a leaf or fruit, or a clear photo, to your Krishi Vigyan Kendra. Once you know the cause, I can look for a product."
WAITING_NOTE = "Before you spray, check the label for the waiting period before harvest."


def about_a_person(text: str) -> bool:
    return bool(PERSON.search(text.lower()))


def near_harvest(text: str) -> bool:
    return bool(HARVEST.search(text.lower()))


def unclear(plan: dict, text: str) -> bool:
    """A sign of trouble that no rule explains. The cause is unknown, so there is nothing sound to sell."""
    if plan["skus"] or plan.get("named_problem"):
        return False
    if plan["blocked"]:                                     # a need rule nearly fitted, but a word ruled it out
        return True
    text = text.lower()
    if plan["needs"]:                                       # the rule explains some words; is a sign left over?
        return any(SIGN.fullmatch(w) for w in plan["unchecked"])
    return bool(SIGN.search(text) and (PLANT.search(text) or (plan["crops"] and not plan["groups"])))
