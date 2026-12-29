"""Kitchen stock page on top of Tandoor. Stock lives in Tandoor; the app only keeps an undo journal."""
import datetime as dt, json, os, sqlite3, threading, time, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import delivery, names, planner, shop, week
from week import Refused

HERE = os.path.dirname(os.path.abspath(__file__))
STATES = {"have": 1.0, "low": 0.25, "out": 0.0}
ENTRIES = "/api/inventory-entry/"
LOCK = threading.Lock()  # one booking at a time, so two phones cannot overwrite each other
api, pages = planner.api, planner.pages
today = dt.date.today


def config():
    with open(os.environ.get("PLANNER_JSON", os.path.join(HERE, "planner.json"))) as f:
        return json.load(f)


def journal():
    db = sqlite3.connect(names.database())
    db.execute("CREATE TABLE IF NOT EXISTS log (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, entry INTEGER, text TEXT, before TEXT, after TEXT, undone INTEGER DEFAULT 0)")
    return shop.tables(db)


def kind(place):
    if place["is_freezer"]:
        return "freezer"
    return "fridge" if any(w in place["name"].lower() for w in ("kühl", "kuehl", "fridge")) else "pantry"


def locations():
    return pages("/api/inventory-location/")


def location(which, locs):
    found = next((l for l in sorted(locs, key=lambda l: l["id"]) if kind(l) == which), None)
    if not found:
        raise Refused(f"Tandoor has no {which} location")
    return {k: found[k] for k in ("id", "name", "is_freezer")}


def unit(name):
    if not name:
        return None
    found = next((u for u in pages("/api/unit/") if u["name"] == name), None)
    return {"id": found["id"], "name": found["name"]} if found else {"name": name}


def snapshot(e):
    return {"amount": round(float(e["amount"]), 4), "unit": e["unit"] and {"id": e["unit"]["id"], "name": e["unit"]["name"]},
            "inventory_location": {k: e["inventory_location"][k] for k in ("id", "name", "is_freezer")},
            "expires": e["expires"] and e["expires"][:10], "note": e["note"] or ""}


def same(a, b):
    key = lambda s: (round(s["amount"], 2), s["inventory_location"]["id"], s["expires"])
    units = {s["unit"]["name"] for s in (a, b) if s["unit"]}
    return key(a) == key(b) and len(units) < 2


def writable(data):
    """Tandoor's API cannot set a unit to empty, so leave it out."""
    return {k: v for k, v in data.items() if not (k == "unit" and v is None)}


def visible(e):
    return float(e["amount"]) > 0 or planner.is_basic(e)


def named(food):
    """What the page shows: the English name as "food", the German one as "de"."""
    de, en = names.pair(food)
    return {"food": en, "de": de}


FOODS = {"at": 0, "list": []}


def read_foods():
    FOODS.update(at=time.monotonic(), list=pages("/api/food/"))


def all_foods():
    """Tandoor takes seconds to list its foods, so keep the list for a while."""
    if not FOODS["list"] or time.monotonic() - FOODS["at"] > 600:
        read_foods()
    return FOODS["list"]


def keep_foods_fresh():
    """Read the list before it gets old, so that no tap has to wait for it."""
    while True:
        for read in (read_foods, lambda: planner.all_recipes(3600)):  # well before a tap would read them again
            try:
                read()
            except Exception as e:  # Tandoor not up yet: both are still read on demand
                print("reading ahead:", e, flush=True)
        time.sleep(540)


def preference(known):
    """Which of two foods with the same name to use: one that was in stock, else the English entry."""
    return lambda f: (f["id"] not in known, f["name"].lower() != names.key(f), f["id"])


def name_food(food_id, req):
    de, en = (str(req.get(k) or "").strip()[:128] for k in ("de", "en"))
    db = names.connect()
    db.execute("INSERT OR REPLACE INTO names VALUES (?,?,?)", (food_id, de, en))
    db.commit()
    planner.CACHE.clear()  # recipes are kept with the foods' old names


def view(e, cfg, fulls):
    basic = planner.is_basic(e)
    best, how = planner.best_before(e, cfg)
    amount, u = float(e["amount"]), (e["unit"] or {}).get("name")
    return {"id": e["id"], **named(e["food"]), "food_id": e["food"]["id"], "place": kind(e["inventory_location"]), "amount": round(amount, 4), "unit": u,
            "full": max([amount] + fulls.get((e["id"], u), [])), "basic": basic,
            "state": next((k for k, v in sorted(STATES.items(), key=lambda x: x[1]) if amount <= v), "have") if basic else None,
            "expires": e["expires"] and e["expires"][:10], "date": None if how == "none" else best.isoformat(),
            "days": None if how == "none" else (best - today()).days, "estimated": how == "estimated",
            "guessed": "guessed" in (e["note"] or "")}


# --- Cooked meals ------------------------------------------------------------
def uses(plan, cfg, inventory):
    """What a planned meal takes from stock: a line per stock entry, and the foods that are not there."""
    p, r = planner.Planner(cfg), planner.load_recipe(plan["recipe"]["id"])
    portions = float(plan["servings"])
    have, basics = {}, set()
    for e in sorted(inventory, key=lambda e: (planner.best_before(e, cfg)[0], e["id"])):  # oldest date first
        if planner.is_basic(e):
            basics.add(names.key(e["food"]))
        elif float(e["amount"]) > 0:
            have.setdefault(names.key(e["food"]), []).append(e)
    wanted = [(i["food"], i["amount"] * portions / r["servings"], i["unit"] or "piece") for i in r["ings"] if not i["optional"] and i["food"] not in p.staples]
    wanted += [(f, g, "g") for f, g in planner.side_of(plan["note"]).items()]
    lines, missing, left = {}, [], {}
    for food, amount, u in wanted:
        hit = next((f for f in [food] + cfg["stand_ins"].get(food, []) if any(left.get(e["id"], float(e["amount"])) > 0 for e in have.get(f, []))), None)
        if not hit:
            if food not in basics:
                missing.append(named({"name": food}))
            continue
        asked = fmt(amount, u) if amount else ""
        for e in have[hit]:
            free = left.get(e["id"], float(e["amount"]))
            if free <= 0:
                continue
            unit_ = (e["unit"] or {}).get("name") or "piece"
            per, grams = p.grams(1, unit_, hit), p.grams(amount, u, food)
            need = amount if unit_ == u else grams / per if grams and per else None
            take = min(need or 0, free)  # 0: the units do not convert, the cook fills it in
            left[e["id"]] = free - take
            line = lines.setdefault(e["id"], {"id": e["id"], **named(e["food"]), "unit": (e["unit"] or {}).get("name"),
                                              "have": round(float(e["amount"]), 4), "take": 0, "for": None if hit == food else food, "recipe": []})
            line["take"] = round(line["take"] + take, 4)
            line["recipe"] += [asked] if asked else []
            if not need or need - take < 1e-6:
                break
            amount *= 1 - take / need
    return list(lines.values()), missing


def meal_record(db, meal):
    """(journal id, record) of a meal that is booked or half booked. Meal rows have entry = -meal plan id."""
    row = db.execute("SELECT id, after FROM log WHERE entry = ? AND undone = 0", (-meal,)).fetchone()
    return (row[0], json.loads(row[1])) if row else (None, None)


def current(entry):
    try:
        return snapshot(api("GET", f"{ENTRIES}{entry}/"))
    except RuntimeError as e:
        if "-> 404" in str(e):
            return None
        raise


def cook_logs(rec, meal):
    return [c for c in pages(f"/api/cook-log/?recipe={rec['recipe']}") if c["comment"] == f"Kitchen app, planned meal {meal}"]


def meals_today():
    cfg, db, day = config(), journal(), today()
    around = f"/api/meal-plan/?from_date={day - dt.timedelta(days=1)}&to_date={day + dt.timedelta(days=1)}"
    out, inventory = [], None
    for plan in pages(around):
        if not plan["recipe"] or planner.day_of(plan) != day:
            continue
        log, rec = meal_record(db, plan["id"])
        meal = {"meal": plan["id"], "type": plan["meal_type"]["name"], "name": plan["recipe"]["name"], "log": log, "picture": planner.picture(plan["recipe"].get("image")),
                "cooked": rec["saved"] if rec else planner.is_cooked(plan), "pending": bool(rec) and not rec["saved"], "lines": [], "missing": []}
        if meal["pending"]:
            meal["lines"] = rec["shown"]
        elif not meal["cooked"]:
            inventory = inventory if inventory is not None else pages(ENTRIES + "?empty=true")
            meal["lines"], meal["missing"] = uses(plan, cfg, inventory)
        out.append(meal)
    return out


def new_record(meal, plan, amounts):
    """Fix what will be booked before anything is written, so that trying again cannot deduct twice."""
    inventory = pages(ENTRIES + "?empty=true")
    shown = uses(plan, config(), inventory)[0]
    asked = {int(k): float(v) for k, v in amounts.items()}
    if set(asked) != {l["id"] for l in shown}:
        raise Refused("Stock changed meanwhile. Check the amounts again")
    lines = []
    for line in shown:
        take = asked[line["id"]]
        if not 0 <= take < 1_000_000:
            raise Refused("Amount is not valid")
        before = snapshot(next(e for e in inventory if e["id"] == line["id"]))
        line["take"] = round(min(take, before["amount"]), 4)  # never below zero
        if line["take"]:
            after = {**before, "amount": round(before["amount"] - line["take"], 4)}
            lines.append({"entry": line["id"], "before": before, "after": after, "done": False})
    return {"name": plan["recipe"]["name"], "recipe": plan["recipe"]["id"], "servings": float(plan["servings"]), "lines": lines, "shown": shown, "saved": False}


def cook(req):
    meal = int(req["meal"])
    db = journal()
    log, rec = meal_record(db, meal)
    if rec and rec["saved"]:
        return {"text": f"{rec['name']} is already marked cooked"}
    plan = api("GET", f"/api/meal-plan/{meal}/")
    if not rec:
        if planner.is_cooked(plan):
            return {"text": "This meal is already marked cooked"}
        if not plan["recipe"]:
            raise Refused("This meal has no recipe")
        rec = new_record(meal, plan, req["amounts"])
        log = record(db, -meal, f"{rec['name']} cooked", None, rec)["log"]

    def keep():
        db.execute("UPDATE log SET after = ? WHERE id = ?", (json.dumps(rec), log))
        db.commit()

    if not planner.is_cooked(plan):  # first, so the planner never replaces a half booked meal
        api("PATCH", f"/api/meal-plan/{meal}/", {"note": f"{planner.COOKED}\n{plan['note'] or ''}"})
    for line in rec["lines"]:
        if line["done"]:
            continue
        now = current(line["entry"])
        if now and same(now, line["before"]):
            api("PATCH", f"{ENTRIES}{line['entry']}/", {"amount": line["after"]["amount"]})
        elif not (now and same(now, line["after"])):
            line["skipped"] = True  # someone changed it since: leave it alone
        line["done"] = True
        keep()
    if not cook_logs(rec, meal):
        api("POST", "/api/cook-log/", {"recipe": rec["recipe"], "servings": rec["servings"], "comment": f"Kitchen app, planned meal {meal}"})
    rec["saved"] = True
    keep()
    skipped = sum(1 for l in rec["lines"] if l.get("skipped"))
    note = f". {skipped} changed meanwhile and stayed as they are, please check" if skipped else ""
    return {"log": log, "text": f"{rec['name']} cooked{note}"}


def uncook(db, log, meal, rec):
    restore = []
    for line in rec["lines"]:
        now = None if line.get("skipped") else current(line["entry"])
        if now and same(now, line["after"]):
            restore.append(line)
        elif now and line["done"] and not same(now, line["before"]):
            raise Refused("Stock of this meal was changed since, so undo would overwrite that")
    for line in restore:
        api("PATCH", f"{ENTRIES}{line['entry']}/", {"amount": line["before"]["amount"]})
    for c in cook_logs(rec, meal):
        api("DELETE", f"/api/cook-log/{c['id']}/")
    try:
        plan = api("GET", f"/api/meal-plan/{meal}/")
        if planner.is_cooked(plan):
            api("PATCH", f"/api/meal-plan/{meal}/", {"note": plan["note"][len(planner.COOKED):].removeprefix("\n")})
    except RuntimeError as e:
        if "-> 404" not in str(e):  # the planned meal was deleted in Tandoor
            raise
    db.execute("UPDATE log SET undone = 1 WHERE id = ?", (log,))
    db.commit()


def state():
    cfg, db = config(), journal()
    fulls = {}
    for entry, before in db.execute("SELECT entry, before FROM log WHERE before IS NOT NULL AND undone = 0"):
        b = json.loads(before)
        fulls.setdefault((entry, (b["unit"] or {}).get("name")), []).append(b["amount"])
    for (after,) in db.execute("SELECT after FROM log WHERE entry < 0 AND undone = 0"):
        for line in json.loads(after)["lines"]:
            fulls.setdefault((line["entry"], (line["before"]["unit"] or {}).get("name")), []).append(line["before"]["amount"])
    log = [{"id": i, "time": ts, "text": text} for i, ts, text in db.execute("SELECT id, ts, text FROM log WHERE undone = 0 ORDER BY id DESC LIMIT 20")]
    entries = [view(e, cfg, fulls) for e in pages(ENTRIES + "?empty=true") if visible(e)]
    have = {names.canon(e["food"]) for e in entries}
    return {"entries": entries, "log": log, "staples": [named({"name": n}) for n in cfg["staples"]],
            "basics": [named({"name": n}) for n in cfg["pantry_starter_list"] if names.canon(n) not in have],
            "units": ["g", "ml", "piece", "package", "tbsp"]}


def record(db, entry, text, before, after):
    cur = db.execute("INSERT INTO log (ts, entry, text, before, after) VALUES (?,?,?,?,?)",
                     (dt.datetime.now().isoformat(timespec="minutes"), entry, text, before and json.dumps(before), json.dumps(after)))
    db.commit()
    return {"log": cur.lastrowid, "entry": entry, "text": text}


def fmt(amount, u):
    return f"{round(amount, 2):g} {u or ''}".strip()


def book(req):
    cfg, action = config(), req.get("action")
    e = api("GET", f"{ENTRIES}{int(req['id'])}/")
    if not visible(e):
        raise Refused("That entry is already used up")
    name, before = e["food"]["name"], snapshot(e)
    basic, frozen = planner.is_basic(e), e["inventory_location"]["is_freezer"]
    day = lambda n: (today() + dt.timedelta(days=n)).isoformat()
    if action in ("used", "toss"):
        change, text = {"amount": 0, "note": "" if basic else before["note"]}, f"{name} {'used up' if action == 'used' else 'thrown away'}"
    elif action == "half" and not basic:
        change = {"amount": round(before["amount"] / 2, 4)}
        text = f"{name}: {fmt(change['amount'], (before['unit'] or {}).get('name'))} left"
    elif action == "move" and not basic:
        to = "fridge" if frozen else "freezer"
        change = {"inventory_location": location(to, locations()), "expires": day(cfg.get("thawed_days", 2) if frozen else cfg.get("freezer_days", 90))}
        text = f"{name} moved to the {to}"
    elif action == "good" and not basic:
        change = {"expires": day(cfg.get("thawed_days", 2))}
        text = f"{name} is good for {cfg.get('thawed_days', 2)} more days"
    elif action in STATES and basic:
        change, text = {"amount": STATES[action]}, f"{name}: {'have it' if action == 'have' else 'running low' if action == 'low' else 'out'}"
    elif action == "edit":
        change = fields(req, before)
        if "de" in req or "en" in req:
            name_food(e["food"]["id"], req)
        text = f"{name} changed"
    else:
        raise Refused("That button does not fit this entry any more")
    after = snapshot(api("PATCH", f"{ENTRIES}{e['id']}/", writable(change)))
    done = record(journal(), e["id"], text, before, after)
    if basic:  # low or out belongs on the shopping list right away
        try:
            shopping(cfg)
        except Exception as err:  # the booking stands; "Update shopping list" catches up
            print("shopping list not updated:", err, flush=True)
    return done


def shopping(cfg, start=None):
    """Write the week from start (or the one written last) to Tandoor's shopping list."""
    db = journal()
    if start:
        db.execute("INSERT OR REPLACE INTO shop_week VALUES (1, ?)", (start.isoformat(),))
        db.commit()
    else:
        row = db.execute("SELECT start FROM shop_week").fetchone()
        start = dt.date.fromisoformat(row[0]) if row else today()
    now, end = today(), start + dt.timedelta(days=6)
    meals = []
    if end >= now:
        for e in pages(f"/api/meal-plan/?from_date={now}&to_date={end}"):
            if e["recipe"] and not planner.is_cooked(e) and now <= planner.day_of(e) <= end:
                meals.append((planner.day_of(e), e, planner.load_recipe(e["recipe"]["id"])))
    inventory = pages(ENTRIES + "?empty=true")
    entries = pages(shop.SHOPPING)
    put = {i for i, in db.execute("SELECT id FROM put")}
    total = shop.needed(cfg, meals, inventory, start, now)
    total = shop.less_bought(cfg, total, [e for e in entries if e["checked"] and e["id"] not in put])
    known = {e["food"]["id"] for e in inventory}

    def food(key):
        same = [f for f in all_foods() if names.key(f) == key]
        best = min(same, key=preference(known), default={"name": key})
        return {k: best[k] for k in ("id", "name", "plural_name") if k in best}

    shop.sync(db, api, entries, total, food, unit)
    return {"text": f"Shopping list updated: {len(total)} to buy"}


def bought(cfg):
    """Ticked in Tandoor and not yet in stock, filled in from the last time."""
    db = journal()
    put = {i for i, in db.execute("SELECT id FROM put")}
    last = last_time(pages(ENTRIES + "?empty=true"), cfg)
    out = []
    for e in pages(shop.SHOPPING):
        if not e["checked"] or e["id"] in put:
            continue
        food = e["food"]
        old = last.get(food["id"], {})
        place = old.get("place", "fridge")
        days = cfg.get("freezer_days", 90) if place == "freezer" else old.get("days") or cfg["shelf_days"].get(names.key(food))
        amount, u = float(e["amount"]), shop.unit_of(e)
        if not amount:
            amount, u = old.get("amount", 1), old.get("unit")
        out.append({"id": e["id"], **named(food), "basic": old.get("basic", False), "place": place, "amount": round(amount, 4),
                    "unit": u or "package", "expires": (today() + dt.timedelta(days=days)).isoformat() if days else ""})
    return sorted(out, key=lambda x: x["food"].lower())


def put_away(req):
    """Book ticked purchases into stock, each shopping entry once."""
    cfg, db = config(), journal()
    items = req["items"]
    # check everything before the first booking
    ready = []
    for item in items:
        sid = int(item["id"])
        if db.execute("SELECT 1 FROM put WHERE id = ?", (sid,)).fetchone() or sid in [r[0] for r in ready]:
            continue
        e = api("GET", f"{shop.SHOPPING}{sid}/")
        if not e["checked"]:
            continue
        entries = pages(ENTRIES + "?empty=true")
        old = item.get("basic") and next((x for x in entries if names.key(x["food"]) == names.key(e["food"]) and planner.is_basic(x)), None)
        data = None if old else fields({k: item.get(k) for k in ("place", "basic", "amount", "unit", "expires")}, None)
        if data and not data["amount"] and not item.get("basic"):
            raise Refused(f"{e['food']['name']}: the amount must be more than zero")
        ready.append((sid, e["food"], old, data, item.get("place")))
    logs = []
    for sid, food, old, data, place in ready:
        if old:
            before = snapshot(old)
            after = snapshot(api("PATCH", f"{ENTRIES}{old['id']}/", {"amount": STATES["have"]}))
            done = record(db, old["id"], f"{food['name']}: have it", before, after)
        else:
            food = {k: food[k] for k in ("id", "name", "plural_name") if k in food}
            new = api("POST", ENTRIES, {**data, "unit": data["unit"] or unit("package"), "food": food})
            what = "" if data["note"] == "basic" else ", " + fmt(data["amount"], (data["unit"] or {}).get("name"))
            done = record(db, new["id"], f"{food['name']}{what} put away in the {place}", None, snapshot(new))
        db.execute("INSERT INTO put VALUES (?,?)", (sid, done["log"]))
        db.commit()
        logs.append(done["log"])
    if not logs:
        return {"text": "Already put away"}
    return {"text": f"{len(logs)} put away", "log": ",".join(map(str, logs))}


def fields(req, before):
    """The exact-amount form: validated values for Tandoor."""
    place = req.get("place")
    if place not in ("fridge", "freezer", "pantry"):
        raise Refused("Pick a place")
    locs = locations()
    out = {}
    if before is None or kind(before["inventory_location"]) != place:
        out["inventory_location"] = location(place, locs)
    if req.get("basic"):
        state_ = req.get("state", "have")
        return {**out, "amount": STATES[state_], "unit": None, "expires": None, "note": "basic"}
    try:
        amount = round(float(str(req.get("amount")).replace(",", ".")), 4)
        expires = req.get("expires") and dt.date.fromisoformat(req["expires"]).isoformat()
    except ValueError:
        raise Refused("Amount or date is not valid")
    if not 0 <= amount < 1_000_000:
        raise Refused("Amount or date is not valid")
    note = "" if before is None or before["note"] == "basic" else before["note"]
    if before is None or amount != before["amount"] or req.get("unit") != (before["unit"] or {}).get("name"):
        note = note.replace("amount guessed; ", "").replace("amount guessed", "")  # now someone looked
    return {**out, "amount": amount, "unit": unit(str(req.get("unit") or "")[:32]), "expires": expires or None, "note": note}


def last_time(entries, cfg):
    """food id -> how it was stocked the last time."""
    out = {}
    for e in sorted(entries, key=lambda e: (e["created_at"], e["id"])):
        food, basic = e["food"], planner.is_basic(e)
        days = None
        if e["expires"] and not e["inventory_location"]["is_freezer"]:
            days = (dt.date.fromisoformat(e["expires"][:10]) - dt.date.fromisoformat(e["created_at"][:10])).days
        old = out.get(food["id"], {})
        out[food["id"]] = {"food_id": food["id"], **named(food), "place": kind(e["inventory_location"]), "basic": basic,
                           "amount": float(e["amount"]) or old.get("amount") or 1, "unit": (e["unit"] or {}).get("name"),
                           "days": days if days and days > 0 else old.get("days") or cfg["shelf_days"].get(names.key(food)),
                           "times": old.get("times", 0) + 1}
    return out


def foods(q):
    cfg = config()
    known = last_time(pages(ENTRIES + "?empty=true"), cfg)
    if not q:
        return sorted(known.values(), key=lambda f: (-f["times"], f["food"]))[:6]
    want, best = q.casefold(), {}
    for f in sorted(all_foods(), key=preference(known)):
        hit = [n for n in (f["name"], *names.pair(f)) if n and want in n.casefold()]
        if hit:
            best.setdefault(names.key(f), (not any(n.casefold().startswith(want) for n in hit), f["id"] not in known, f["name"].lower(), f))
    return [known.get(f["id"]) or {"food_id": f["id"], **named(f), "place": "fridge", "basic": False, "amount": 1, "unit": "piece",
                                   "days": cfg["shelf_days"].get(names.key(f))} for *_, f in sorted(best.values(), key=lambda x: x[:3])[:6]]


def add(req):
    cfg = config()
    entries = pages(ENTRIES + "?empty=true")
    if req.get("food_id"):
        food = api("GET", f"/api/food/{int(req['food_id'])}/")
    else:
        name = str(req.get("name") or "").strip()[:128]
        if not name:
            raise Refused("The food needs a name")
        same = lambda: [f for f in all_foods() if names.key(f) == names.canon(name) or f["name"].lower() == name.lower()]
        found = same()
        if not found:  # it may be new since the list was read; reading it takes seconds, so only then
            FOODS["list"] = []
            found = same()
        food = min(found, key=preference({e["food"]["id"] for e in entries}), default={"name": name})
    food = {k: food[k] for k in ("id", "name", "plural_name") if k in food}
    last = last_time(entries, cfg).get(food.get("id"), {})
    values = {"place": "fridge", "basic": False, "amount": 1, "unit": "piece", "days": cfg["shelf_days"].get(names.key(food)), **last}
    values.update({k: req[k] for k in ("place", "basic", "amount", "unit", "expires") if k in req})
    if values["days"] and values["place"] != "freezer" and "expires" not in req:
        values["expires"] = (today() + dt.timedelta(days=values["days"])).isoformat()
    if values["place"] == "freezer" and "expires" not in req:
        values["expires"] = (today() + dt.timedelta(days=cfg.get("freezer_days", 90))).isoformat()
    # a basic exists once: adding it again means "have it"
    old = values["basic"] and next((e for e in entries if names.key(e["food"]) == names.key(food) and planner.is_basic(e)), None)
    if old:
        return book({"id": old["id"], "action": "have"})
    data = fields(values, None)
    if not data["amount"] and not values["basic"]:
        raise Refused("The amount must be more than zero")
    e = api("POST", ENTRIES, {**data, "unit": data["unit"] or unit("package"), "food": food})  # Tandoor requires a unit
    where = values["place"]
    text = f"{food['name']}{'' if values['basic'] else ', ' + fmt(data['amount'], (data['unit'] or {}).get('name'))} added to the {where}"
    return record(journal(), e["id"], text, None, snapshot(e))


def read_delivery(req):
    """What a pasted delivery message would add. Writes nothing."""
    locs, entries = locations(), pages(ENTRIES + "?empty=true")
    stocked, used = last_time(entries, config()), {e["food"]["id"] for e in entries}
    foods, found = all_foods(), {}
    for f in sorted(foods, key=preference(used)):
        found.setdefault(names.key(f), f)
    items = delivery.read(str(req.get("text") or ""), foods)
    if not items:
        raise Refused("No food found in that text")
    for item in items:
        key, food = item.pop("key"), None
        item["known"] = bool(key)
        if key:
            food = found.get(key)
            item.update(named(food or {"name": key}))
        else:
            item.update(food=item["name"], de=item["name"])
        item["food_id"] = food["id"] if food else None
        item["place"] = stocked[food["id"]]["place"] if food and food["id"] in stocked else "fridge"
    return {"items": items, "places": sorted({kind(l) for l in locs})}


def save_delivery(req):
    """Every item becomes its own stock entry; the journal keeps them together, so one undo removes all."""
    cfg, items = config(), req["items"]
    if not 0 < len(items) <= 60:
        raise Refused("Nothing to add")
    used = {e["food"]["id"] for e in pages(ENTRIES + "?empty=true")}
    FOODS["list"] = []  # some may be new since the list was read
    ready = []
    for item in items:  # check everything before the first write
        if item.get("food_id"):
            food = api("GET", f"/api/food/{int(item['food_id'])}/")
        else:
            name = str(item.get("name") or "").strip()[:128]
            if not name:
                raise Refused("The food needs a name")
            same_name = [f for f in all_foods() if names.key(f) == names.canon(name) or f["name"].lower() == name.lower()]
            food = min(same_name, key=preference(used), default={"name": name})
        data = fields({"place": item["place"], "amount": item["amount"], "unit": item["unit"]}, None)
        if not data["amount"]:
            raise Refused("The amount must be more than zero")
        days = cfg.get("freezer_days", 90) if item["place"] == "freezer" else cfg["shelf_days"].get(names.key(food))
        note = "SoLaWi; " + ("amount guessed; " if item.get("guessed") else "") + str(item.get("text") or "")[:80]
        data.update(expires=(today() + dt.timedelta(days=days)).isoformat() if days else None, note=note, unit=data["unit"] or unit("package"))
        ready.append({**data, "food": {k: food[k] for k in ("id", "name", "plural_name") if k in food}})
    FOODS["list"] = []
    db, added = journal(), []
    log = record(db, 0, "SoLaWi delivery", None, {"added": added})["log"]  # entry 0: a whole delivery
    for data in ready:
        e = api("POST", ENTRIES, data)
        added.append({"entry": e["id"], "snapshot": snapshot(e)})
        text = f"SoLaWi delivery, {len(added)} item{'s' if len(added) > 1 else ''} added"
        db.execute("UPDATE log SET text = ?, after = ? WHERE id = ?", (text, json.dumps({"added": added}), log))
        db.commit()
    return {"log": log, "text": text}


def undo_delivery(db, log):
    added = json.loads(db.execute("SELECT after FROM log WHERE id = ?", (log,)).fetchone()[0])["added"]
    there = [(a, current(a["entry"])) for a in added]
    if any(now and not same(now, a["snapshot"]) for a, now in there):
        raise Refused("Something from this delivery was changed since. Undo those changes first")
    for a, now in there:
        if now:
            api("DELETE", f"{ENTRIES}{a['entry']}/")
        db.execute("UPDATE log SET undone = 1 WHERE entry = ?", (a["entry"],))
    db.execute("UPDATE log SET undone = 1 WHERE id = ?", (log,))
    db.commit()


def undo(req):
    """One booking, or several at once as "3,4,5" (a whole Put away)."""
    ids = sorted((int(i) for i in str(req["log"]).split(",")), reverse=True)
    done = [undo_one(i) for i in ids]
    return done[0] if len(done) == 1 else {"text": f"Undone: {len(done)} changes"}


def undo_one(log_id):
    db = journal()
    row = db.execute("SELECT entry, text, before FROM log WHERE id = ? AND undone = 0", (log_id,)).fetchone()
    if not row:
        raise Refused("That change is already undone")
    entry, text, before = row
    if entry == 0:
        undo_delivery(db, log_id)
        return {"text": "Undone: " + text}
    if entry < 0:
        uncook(db, log_id, -entry, meal_record(db, -entry)[1])
        return {"text": "Undone: " + text}
    newest = json.loads(db.execute("SELECT after FROM log WHERE entry = ? AND undone = 0 ORDER BY id DESC LIMIT 1", (entry,)).fetchone()[0])
    if not same(snapshot(api("GET", f"{ENTRIES}{entry}/")), newest):
        raise Refused("This entry was changed since, so undo would overwrite that")
    if before is None:
        api("DELETE", f"{ENTRIES}{entry}/")
    else:
        api("PATCH", f"{ENTRIES}{entry}/", writable(json.loads(before)))
    # undoing an older change also reverts the later ones on the same entry
    db.execute("DELETE FROM put WHERE log IN (SELECT id FROM log WHERE entry = ? AND id >= ?)", (entry, log_id))
    db.execute("UPDATE log SET undone = 1 WHERE entry = ? AND id >= ?", (entry, log_id))
    db.commit()
    return {"text": "Undone: " + text}


def saved(req):
    """Save the previewed week, then bring the shopping list in line with it."""
    cfg = config()
    out = week.save(cfg, req)
    try:
        shopping(cfg, week.date(req))
    except Exception as err:
        print("shopping list not updated:", err, flush=True)
        raise Refused('The week is saved, but the shopping list was not updated. Tap "Update shopping list".')
    return out


def grid_write(fn, req):
    """A change in the week grid. The shopping list follows if it was written for the days that changed."""
    cfg = config()
    out = fn(cfg, req)
    days, recipe = out.pop("days"), out.pop("shop")
    row = journal().execute("SELECT start FROM shop_week").fetchone()
    if recipe and row and any(0 <= (dt.date.fromisoformat(d) - dt.date.fromisoformat(row[0])).days < 7 for d in days):
        try:
            shopping(cfg)
        except Exception as err:  # the change stands; "Update shopping list" catches up
            print("shopping list not updated:", err, flush=True)
    return out


def ask(query):
    """The read-only questions of the week grid."""
    q = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
    cfg, start = config(), dt.date.fromisoformat(q["start"])
    if "meal" in q:
        return week.suggest(cfg, start, dt.date.fromisoformat(q["date"]), q["meal"], int(q.get("page", 0)))
    return week.grid(cfg, start)


WRITES = {**{f"/api/grid/{f.__name__}": (lambda req, f=f: grid_write(f, req)) for f in (week.move, week.add, week.change, week.remove, week.undo)},
          "/api/book": book, "/api/add": add, "/api/undo": undo, "/api/cook": cook, "/api/putaway": put_away,
          "/api/delivery/read": read_delivery, "/api/delivery/save": save_delivery,
          "/api/shopping": lambda req: shopping(config(), week.date(req)), "/api/save": saved,
          **{f"/api/{f.__name__}": (lambda req, f=f: f(config(), req)) for f in (week.plan, week.swap, week.discard, week.mark)}}
FILES = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript"), "/grid.js": ("grid.js", "text/javascript"), "/style.css": ("style.css", "text/css"),
         "/manifest.json": ("manifest.json", "application/manifest+json"), "/favicon.ico": ("favicon.ico", "image/x-icon"), "/favicon.svg": ("favicon.svg", "image/svg+xml"), "/logo.svg": ("logo.svg", "image/svg+xml"),
         **{f"/{n}": (n, "image/png") for n in ("apple-touch-icon.png", "icon-192.png", "icon-512.png", "maskable-512.png")}}
CSP = "default-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; frame-ancestors 'none'"


def tandoor_file(path):
    """The phone cannot reach Tandoor's own address, so the app hands the picture on."""
    with urllib.request.urlopen(os.environ.get("TANDOOR_URL", "http://127.0.0.1:8100") + path, timeout=30) as r:
        return r.read(), r.headers.get_content_type()


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def send(self, code, body, ctype="application/json", cache="no-cache"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        for k, v in (("Content-Type", ctype), ("Content-Length", str(len(data))), ("Cache-Control", cache),
                     ("Content-Security-Policy", CSP), ("X-Content-Type-Options", "nosniff")):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def known_host(self):
        """Refuse other host names, so a foreign page cannot reach the app by DNS rebinding."""
        return self.headers.get("Host", "") in os.environ.get("ALLOWED_HOSTS", "localhost:8110,127.0.0.1:8110").split(",")

    def run(self, fn):
        try:
            self.send(200, fn())
        except Refused as e:
            self.send(409, {"error": str(e)})
        except (KeyError, ValueError, TypeError):
            self.send(400, {"error": "Bad request"})
        except Exception as e:  # Tandoor down or refusing: log it, tell the phone
            self.log_error("%s", e)
            self.send(502, {"error": "Tandoor did not accept that"})

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if not self.known_host():
            return self.send(403, {"error": "Unknown host"})
        if url.path in FILES:
            name, ctype = FILES[url.path]
            with open(os.path.join(HERE, "static", name), "rb") as f:
                return self.send(200, f.read(), ctype)
        if planner.PICTURE.fullmatch(url.path):
            try:
                body, ctype = tandoor_file(url.path)
            except OSError:
                return self.send(404, {"error": "No picture"})
            return self.send(200, body, ctype, "max-age=604800")  # a new picture gets a new name
        if url.path == "/api/state":
            return self.run(state)
        if url.path == "/api/today":
            return self.run(meals_today)
        if url.path == "/api/bought":
            return self.run(lambda: bought(config()))
        if url.path == "/api/foods":
            return self.run(lambda: foods(urllib.parse.parse_qs(url.query).get("q", [""])[0][:64]))
        if url.path in ("/api/grid", "/api/suggest"):
            return self.run(lambda: ask(url.query))
        if url.path == "/api/recipes":
            return self.run(lambda: week.find(urllib.parse.parse_qs(url.query).get("q", [""])[0][:64]))
        if url.path == "/api/week":
            def shown():
                start = urllib.parse.parse_qs(url.query).get("start", [""])[0]
                with LOCK:
                    return week.shown(config(), dt.date.fromisoformat(start) if start else today() + dt.timedelta(days=1))
            return self.run(shown)
        self.send(404, {"error": "Not found"})

    def do_POST(self):
        # A foreign page cannot set X-Kitchen without a CORS preflight, which this server never grants.
        origin = self.headers.get("Origin")
        own = origin is None or urllib.parse.urlsplit(origin).netloc == self.headers.get("Host")
        if not self.known_host() or self.headers.get("X-Kitchen") != "1" or not own:
            return self.send(403, {"error": "Only the app's own page may change things"})
        fn = WRITES.get(self.path)
        if not fn:
            return self.send(404, {"error": "Not found"})

        def locked():
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= (65536 if self.path in ("/api/putaway", "/api/delivery/read", "/api/delivery/save") else 4096):
                raise ValueError
            req = json.loads(self.rfile.read(size))
            with LOCK:
                return fn(req)
        self.run(locked)


if __name__ == "__main__":
    threading.Thread(target=keep_foods_fresh, daemon=True).start()
    ThreadingHTTPServer((os.environ.get("BIND", "127.0.0.1"), int(os.environ.get("PORT", "8110"))), Handler).serve_forever()
