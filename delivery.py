"""Reads a pasted SoLaWi delivery message without AI: one item per food, each tied to a known name if one fits."""
import re

import names

# typical share of one delivery, used when the message names no amount (it usually does not)
GUESSES = {"potato": (1500, "g"), "carrot": (1000, "g"), "beetroot": (500, "g"), "turnip": (500, "g"),
           "cavolo nero": (250, "g"), "red onion": (4, "piece"), "pak choi": (2, "piece")}
ALIASES = {"herbstrübe": "turnip", "mairübe": "turnip", "karotte": "carrot"}  # words no food list has
SPLIT = re.compile(r"[;\n•·:]|,(?!\d)|(?<!\d),|\s(und/oder|oder|und|&|\+)\s")
AMOUNT = re.compile(r"(\d+(?:[.,]\d+)?)\s*(kg|g|stück|stk\.?|x|bund|kopf|köpfe)?(?![\wäöü])", re.I)


def forms(word):
    """The word and its likely singulars (Kartoffeln, Möhren, Tomaten)."""
    return [word] + [word[:-len(end)] for end in ("n", "en", "e", "s") if word.endswith(end) and len(word) > len(end) + 2]


def index(foods):
    """Every name a food goes by, lower case and without spaces -> its English key."""
    out = {}
    for name in [*names.EN_DE, *names.DE_EN]:
        out[name.replace(" ", "")] = names.canon(name)
    for f in foods:
        for name in (f["name"], *names.pair(f)):
            if name:
                out[name.lower().replace(" ", "")] = names.key(f)
    out.update(ALIASES)
    return out


def match(part, known):
    """The key of the longest run of words that names a food, else None."""
    words = re.sub(r"\smit\s.*$", "", part.lower()).split()
    for size in range(len(words), 0, -1):
        for start in range(len(words) - size + 1):
            run = words[start:start + size]
            hit = next((known[w] for w in forms("".join(run)) if w in known), None)
            if hit:
                return hit
    return None


def read(text, foods):
    """[{text, name, key, amount, unit, guessed, either}] in the order of the message. key is None when unknown."""
    known, out, either = index(foods), [], False
    for part in SPLIT.split(re.sub(r"\([^)]*\)", " ", text)):
        if part in ("und/oder", "oder"):
            either = True
            if out:
                out[-1]["either"] = True
            continue
        part = (part or "").strip(" \t\r-–*.!?")
        if part in ("und", "&", "+") or not re.search(r"[^\W\d_]{2}", part):
            continue
        found = AMOUNT.search(part)
        rest = (part[:found.start()] + part[found.end():]).strip(" -–") if found else part
        key = match(rest, known)
        if found:
            n, u = float(found[1].replace(",", ".")), (found[2] or "").lower()
            amount, unit = (n * 1000 if u == "kg" else n), "g" if u in ("kg", "g") else "piece"
        else:
            amount, unit = GUESSES.get(key, (1, "piece"))
        out.append({"text": part[:80], "name": rest[:128], "key": key, "amount": amount, "unit": unit, "guessed": not found, "either": either})
        either = False
    return out[:60]
