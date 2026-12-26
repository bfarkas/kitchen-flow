"""The Plan screen: preview a week, swap single meals, save it, mark dishes. The planning is planner.py's.

shortcut: the unsaved preview lives in memory, shared by all phones and gone after a restart; store it if that hurts.
"""
import datetime as dt, re

import names, planner

DRAFT = {}  # start date -> preview that is not saved yet


class Refused(Exception):
    """The request cannot be carried out; the message is shown to the user."""


def named(food):
    de, en = names.pair({"name": food})
    return {"food": en, "de": de}


def signature(entries):
    return sorted((e["id"], e["from_date"], (e["recipe"] or {}).get("id"), e["note"] or "") for e in entries)


def meal(day, kind, recipe=None, **more):
    return {"day": day, "meal": kind, "recipe": recipe, "name": recipe["name"] if recipe else "", "uses": [], "side": {}, "buy": {}, "hand": False, "entry": None,
            "servings": 0, "note": "", "cooked": False, **more}


def from_entry(e, byid):
    """A meal as it is saved in Tandoor. A planner note says what it uses and buys."""
    note = e["note"] or ""

    def listed(label):
        line = re.search(rf"^{label}: (.*)$", note, re.M)
        return [x for x in line[1].split(", ") if x != "nothing"] if line and planner.is_mine(e) else []

    r = byid.get((e["recipe"] or {}).get("id"))
    return meal(planner.day_of(e), planner.meal_of(e), r, name=r["name"] if r else e["title"], uses=listed("From stock"), side=planner.side_of(note),
                buy={f: (0, None) for f in listed("To buy")}, hand=not planner.is_mine(e), cooked=planner.is_cooked(e), entry=e["id"], servings=float(e["servings"]))


def ordered(meals):
    return sorted(meals, key=lambda m: (m["day"], m["meal"] != "lunch", m["entry"] or 0))


def inventory():
    return planner.pages("/api/inventory-entry/?empty=true")


def view(cfg, start, draft, meals, stock=()):
    def mark(r):
        words = r["keywords"] if r else []
        return "no" if cfg["no_keyword"] in words else "yes" if cfg["yes_keyword"] in words else None

    out = [{"date": m["day"].isoformat(), "meal": m["meal"], "name": m["name"], "recipe": m["recipe"] and m["recipe"]["id"], "picture": m["recipe"] and m["recipe"]["picture"],
            "minutes": m["recipe"] and m["recipe"]["minutes"], "mark": mark(m["recipe"]), "hand": m["hand"], "cooked": m["cooked"], "new": m["entry"] is None,
            "uses": [named(f) for f in m["uses"]], "side": [{**named(f), "grams": round(g), "dish": planner.dish_of(cfg, f)} for f, g in m["side"].items()],
            "buy": [named(f) for f in sorted(m["buy"])]} for m in ordered(meals)]
    shop = [{**named(f), "amount": planner.fmt(x, u).strip()} for f, x, u in planner.shopping_list([m["buy"] for m in meals], stock)] if draft else []
    return {"start": start.isoformat(), "meals": cfg["meals"], "draft": draft, "plan": out, "shopping": shop}


def shown(cfg, start):
    """The preview if there is one, otherwise the week as Tandoor has it."""
    if start in DRAFT:
        d = DRAFT[start]
        return view(cfg, start, True, d["meals"], d["stock"])
    end = start + dt.timedelta(days=6)
    entries = planner.pages(f"/api/meal-plan/?from_date={start}&to_date={end}")
    entries = [e for e in entries if start <= planner.day_of(e) <= end]
    byid = {i: planner.load_recipe(i) for i in {e["recipe"]["id"] for e in entries if e["recipe"]}}
    return view(cfg, start, False, [from_entry(e, byid) for e in entries])


def date(req):
    return dt.date.fromisoformat(req["start"])


def plan(cfg, req):
    start = date(req)
    meals = {k: [d for d in planner.DAYS if d in req["meals"][k]] for k in ("lunch", "dinner")}
    if not any(meals.values()):
        raise Refused("Pick at least one meal")
    cfg = {**cfg, "meals": meals}
    w, stock = planner.week(cfg, start), inventory()
    got = planner.propose(cfg, w, stock)
    new = []
    for day, kind, r, s, side in got["result"]:
        if r:
            new.append(meal(day, kind, r, uses=sorted(s["used"]), side=side, buy=s["buy"], servings=cfg["portions"],
                            note=planner.note_of(cfg, s["total"], sorted(s["used"]), side, sorted(s["buy"]))))
        else:
            new.append(meal(day, kind, name="Nothing fits"))
    kept = [from_entry(e, w["byid"]) for e in w["inside"] if e not in got["mine"]]
    DRAFT[start] = {"w": w, "meals": kept + new, "stock": stock, "seen": {}, "old": got["mine"], "sig": signature(w["inside"])}
    return view(cfg, start, True, kept + new, stock)


def swap(cfg, req):
    """Another recipe for one meal; every other meal of the week stays as it is."""
    start, day, kind = date(req), dt.date.fromisoformat(req["date"]), req["meal"]
    d = DRAFT.get(start)
    if not d:  # swapping in a saved week
        w = planner.week(cfg, start)
        d = {"w": w, "meals": [from_entry(e, w["byid"]) for e in w["inside"]], "seen": {}, "old": [], "sig": signature(w["inside"])}
    at = next((m for m in d["meals"] if (m["day"], m["meal"]) == (day, kind) and not m["hand"]), None)
    if not at:
        raise Refused("That meal cannot be swapped. Plan the week again.")
    rest = [m for m in d["meals"] if m is not at]
    # a cooked meal has left the stock already, so it takes nothing again
    fixed = [(m["day"], m["meal"], m["recipe"], 0 if m["cooked"] else m["servings"], {} if m["cooked"] else m["side"]) for m in rest if m["recipe"]]
    w, stock, p = d["w"], inventory(), planner.Planner(cfg)
    seen = d["seen"].setdefault((day, kind), set())
    if at["recipe"]:
        seen.add(at["name"])
    left = planner.stock_from(p, stock, dt.date.today())
    for again in (True, False):
        _, _, r, s, side = p.plan(w["recipes"], left, [(day, kind)], fixed, w["recent"] | seen)[0][0]
        if r or not again:
            break
        seen.intersection_update({at["name"]})  # every other recipe was offered: start over
    if not r:
        raise Refused("No other recipe fits this meal")
    new = meal(day, kind, r, uses=sorted(s["used"]), side=side, buy=s["buy"], servings=cfg["portions"],
               note=planner.note_of(cfg, s["total"], sorted(s["used"]), side, sorted(s["buy"])))
    if at["entry"]:
        d["old"] = d["old"] + [{"id": at["entry"]}]
    d.update(meals=rest + [new], stock=stock)
    DRAFT[start] = d
    return view(cfg, start, True, d["meals"], stock)


def save(cfg, req):
    start = date(req)
    d = DRAFT.get(start)
    if not d:
        raise Refused("Nothing to save. Plan the week again.")
    end = start + dt.timedelta(days=6)
    now = [e for e in planner.pages(f"/api/meal-plan/?from_date={start}&to_date={end}") if start <= planner.day_of(e) <= end]
    if signature(now) != d["sig"]:
        del DRAFT[start]
        raise Refused("The meal plan was changed in Tandoor meanwhile. Plan the week again.")
    new = [(m["day"], m["meal"], m["recipe"], m["note"]) for m in ordered(d["meals"]) if m["entry"] is None and m["recipe"]]
    del DRAFT[start]  # even if Tandoor fails half way, the next look shows what is really there
    planner.save(cfg, d["old"], new)
    return shown(cfg, start)


def discard(cfg, req):
    DRAFT.pop(date(req), None)
    return shown(cfg, date(req))


def mark(cfg, req):
    """Set "would cook", "would not cook" or neither on a recipe in Tandoor."""
    rid, which = int(req["recipe"]), req["mark"]
    words = {"yes": cfg["yes_keyword"], "no": cfg["no_keyword"], None: None}
    word = words[which]
    keep = [k["name"] for k in planner.api("GET", f"/api/recipe/{rid}/")["keywords"] if k["name"] not in words.values()]
    now = keep + ([word] if word else [])
    planner.api("PATCH", f"/api/recipe/{rid}/", {"keywords": [{"name": n} for n in now]})
    for d in DRAFT.values():
        for r in d["w"]["recipes"]:
            if r["id"] == rid:
                r["keywords"] = now
    return shown(cfg, date(req))
