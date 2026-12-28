"""The Plan screen: preview a week, swap single meals, save it, mark dishes. The planning is planner.py's.

shortcut: the unsaved preview lives in memory, shared by all phones and gone after a restart; store it if that hurts.
"""
import datetime as dt, re

import names, planner, shop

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
        line = re.search(rf"^{label}: (.*)$", planner.split_note(note)[1], re.M)
        return [x for x in line[1].split(", ") if x != "nothing"] if line else []

    r = byid.get((e["recipe"] or {}).get("id"))
    return meal(planner.day_of(e), planner.meal_of(e), r, name=r["name"] if r else e["title"], uses=listed("From stock"), side=planner.side_of(note),
                buy={f: (0, None) for f in listed("To buy")}, hand=not planner.is_mine(e), cooked=planner.is_cooked(e), entry=e["id"], servings=float(e["servings"]))


def ordered(meals):
    return sorted(meals, key=lambda m: (m["day"], shop.rank(m["meal"]), m["entry"] or 0))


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


# --- The week as a grid: days across, meals down. Every change is written to Tandoor at once. ----------------
TIMES = {"breakfast": "08:00", "lunch": "12:30", "dinner": "18:30"}
UNDO = {}  # token -> how to take a change back; gone after a restart
TITLE = 64  # Tandoor's limit for a meal without a recipe


def entry_view(e):
    r = e["recipe"]
    return {"id": e["id"], "date": planner.day_of(e).isoformat(), "meal": planner.meal_of(e), "name": r["name"] if r else e["title"],
            "recipe": r and r["id"], "note": planner.split_note(e["note"])[2], "cooked": planner.is_cooked(e)}


def between(first, last):
    return [e for e in planner.pages(f"/api/meal-plan/?from_date={first}&to_date={last}") if first <= planner.day_of(e) <= last]


def grid(cfg, start):
    entries = between(start, start + dt.timedelta(days=6))
    return {"start": start.isoformat(), "entries": [entry_view(e) for e in sorted(entries, key=lambda e: e["id"])]}


def slot(cfg, day, meal):
    """The fields that put a meal plan entry into a cell."""
    if meal not in planner.MEALS:
        raise Refused("That is not a meal")
    types = {t["name"].lower(): t for t in planner.pages("/api/meal-type/")}
    time = {**TIMES, **cfg.get("meal_times", {})}[meal]
    if meal not in types:
        types[meal] = planner.api("POST", "/api/meal-type/", {"name": meal.capitalize(), "time": time})
    when = dt.datetime.combine(dt.date.fromisoformat(day), dt.time.fromisoformat(time), planner.ZoneInfo("Europe/Berlin")).isoformat()
    return {"from_date": when, "to_date": when, "meal_type": types[meal]}


def body_of(e):
    r = e["recipe"]
    return {"recipe": r and {"id": r["id"], "name": r["name"]}, "title": e["title"] or "", "note": e["note"] or "", "servings": float(e["servings"]),
            "from_date": e["from_date"], "to_date": e.get("to_date") or e["from_date"], "meal_type": e["meal_type"]}


def done(cfg, req, text, back, days, recipe):
    """The answer to a change: the week as it is now, and how to undo. DRAFT previews no longer match it."""
    DRAFT.clear()
    token = str(max(map(int, UNDO), default=0) + 1)
    UNDO[token] = (back, days, recipe)
    for old in list(UNDO)[:-20]:
        del UNDO[old]
    return {**grid(cfg, date(req)), "text": text, "undo": token, "days": days, "shop": recipe}


def entry(req):
    return planner.api("GET", f"/api/meal-plan/{int(req['id'])}/")


def move(cfg, req):
    e = entry(req)
    to = slot(cfg, req["date"], req["meal"])
    before = {k: body_of(e)[k] for k in ("from_date", "to_date", "meal_type", "note")}
    planner.api("PATCH", f"/api/meal-plan/{e['id']}/", {**to, "note": planner.keep_note(*planner.split_note(e["note"]))})
    name = entry_view(e)["name"]
    return done(cfg, req, f"{name} moved to {dt.date.fromisoformat(req['date']):%a} {req['meal']}",
                lambda: planner.api("PATCH", f"/api/meal-plan/{e['id']}/", before),
                [planner.day_of(e).isoformat(), req["date"]], bool(e["recipe"]))


def user_note(req):
    text = str(req.get("note") or "").strip()[:1000]
    while text.startswith((planner.MARK, planner.KEPT, planner.COOKED)):  # these words steer the planner
        text = text.split("]", 1)[1].strip()
    return text


def add(cfg, req):
    title = str(req.get("title") or "").strip()[:TITLE]
    recipe, note = None, user_note(req)
    if req.get("recipe"):
        r = planner.load_recipe(int(req["recipe"]))
        recipe, title = {"id": r["id"], "name": r["name"]}, ""
        p = planner.Planner(cfg)
        stock = planner.stock_from(p, inventory(), dt.date.today())
        score = p.score(r, stock, dt.date.fromisoformat(req["date"]), cfg["portions"])
        side = p.sides(r, score, stock, cfg["portions"]) if req["meal"] != "breakfast" else {}
        system = planner.note_of(cfg, score["total"], sorted(score["used"]), side, sorted(score["buy"]))
        note = planner.keep_note("", system, note)
    elif not title:
        raise Refused("Type a name first")
    new = planner.api("POST", "/api/meal-plan/", {"recipe": recipe, "title": title, "note": note, "servings": cfg["portions"],
                                                  **slot(cfg, req["date"], req["meal"])})
    return done(cfg, req, f"{recipe['name'] if recipe else title} added",
                lambda: planner.api("DELETE", f"/api/meal-plan/{new['id']}/"), [req["date"]], bool(recipe))


def change(cfg, req):
    """A new note, and for a meal without a recipe a new name."""
    e = entry(req)
    head, system, _ = planner.split_note(e["note"])
    before = {"title": e["title"] or "", "note": e["note"] or ""}
    new = {"note": planner.keep_note(head, system, user_note(req))}
    if not e["recipe"]:
        new["title"] = str(req.get("title") or "").strip()[:TITLE] or e["title"]
    planner.api("PATCH", f"/api/meal-plan/{e['id']}/", new)
    return done(cfg, req, "Saved", lambda: planner.api("PATCH", f"/api/meal-plan/{e['id']}/", before), [], False)


def remove(cfg, req):
    e = entry(req)
    body = body_of(e)
    planner.api("DELETE", f"/api/meal-plan/{e['id']}/")
    return done(cfg, req, f"{entry_view(e)['name']} removed", lambda: planner.api("POST", "/api/meal-plan/", body),
                [planner.day_of(e).isoformat()], bool(e["recipe"]))


def undo(cfg, req):
    step = UNDO.pop(str(req["undo"]), None)
    if not step:
        raise Refused("That cannot be undone any more")
    back, days, recipe = step
    back()
    DRAFT.clear()
    return {**grid(cfg, date(req)), "text": "Undone", "days": days, "shop": recipe}


def suggest(cfg, start, day, meal, page):
    """Three dishes for one cell: cooked from what is at home first, with as little to buy as possible."""
    if meal not in planner.MEALS:
        raise Refused("That is not a meal")
    p, today = planner.Planner(cfg), dt.date.today()
    recipes = planner.all_recipes()
    byid = {r["id"]: r for r in recipes}
    entries = between(start - dt.timedelta(days=cfg["no_repeat_days"]), start + dt.timedelta(days=6))
    taken = {e["recipe"]["id"] for e in entries if e["recipe"]}
    stock = planner.stock_from(p, inventory(), today)
    for e in entries:  # what other meals still to come will use is not there any more
        r = e["recipe"] and byid.get(e["recipe"]["id"])
        if r and planner.day_of(e) >= max(today, start) and not planner.is_cooked(e):
            p.deduct(stock, p.needs(r, stock, float(e["servings"]) or cfg["portions"])[0])
            p.deduct(stock, planner.side_of(e["note"]))
    skip = {w.lower() for w in cfg["exclude_keywords"].get(meal, ["dessert"])}

    def fits(r):
        words = {w.lower() for w in r["keywords"]}
        if r["id"] in taken or cfg["no_keyword"].lower() in words or words & skip or p.group(r) in cfg["skip_groups"]:
            return False
        if meal == "breakfast" and "breakfast" not in words:
            return False
        if day.weekday() < 5 and r["minutes"] > cfg["max_minutes_weekday"]:
            return False
        return any(i["food"] not in p.staples and not i["optional"] for i in r["ings"])

    ranked = []
    for r in filter(fits, recipes):
        s = p.score(r, stock, day, cfg["portions"])
        if meal != "breakfast":
            p.sides(r, s, stock, cfg["portions"])
        ranked.append((not s["used"], len(s["buy"]), -round(s["total"], 6), r["name"], r["id"], r, s))
    ranked.sort(key=lambda x: x[:5])
    at = page * 3 if 0 <= page * 3 < len(ranked) else 0
    return {"page": at // 3, "more": len(ranked) > 3, "ideas": [
        {"recipe": r["id"], "name": r["name"], "minutes": r["minutes"], "picture": r.get("picture"),
         "uses": [named(f) for f in sorted(s["used"])], "buy": [named(f) for f in sorted(s["buy"])]} for *_, r, s in ranked[at:at + 3]]}


def find(q):
    """Recipes whose name holds every typed word."""
    words = q.lower().split()
    hits = [x for x in planner.pages("/api/recipe/?query=" + planner.urllib.parse.quote(q)) if all(w in x["name"].lower() for w in words)] if words else []
    return [{"recipe": x["id"], "name": x["name"]} for x in sorted(hits, key=lambda x: (len(x["name"]), x["name"]))[:8]]
