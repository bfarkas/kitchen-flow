"""Kitchen stock page on top of Tandoor. Stock lives in Tandoor; the app only keeps an undo journal."""
import datetime as dt, json, os, sqlite3, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import names, planner, week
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
    return db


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


def all_foods():
    """Tandoor takes seconds to list its foods, so keep the list for a while."""
    if not FOODS["list"] or time.monotonic() - FOODS["at"] > 600:
        FOODS.update(at=time.monotonic(), list=pages("/api/food/"))
    return FOODS["list"]


def preference(known):
    """Which of two foods with the same name to use: one that was in stock, else the English entry."""
    return lambda f: (f["id"] not in known, f["name"].lower() != names.key(f), f["id"])


def name_food(food_id, req):
    de, en = (str(req.get(k) or "").strip()[:128] for k in ("de", "en"))
    db = names.connect()
    db.execute("INSERT OR REPLACE INTO names VALUES (?,?,?)", (food_id, de, en))
    db.commit()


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


def state():
    cfg, db = config(), journal()
    fulls = {}
    for entry, before in db.execute("SELECT entry, before FROM log WHERE before IS NOT NULL AND undone = 0"):
        b = json.loads(before)
        fulls.setdefault((entry, (b["unit"] or {}).get("name")), []).append(b["amount"])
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
    return record(journal(), e["id"], text, before, after)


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
        FOODS["list"] = []  # it may be new since the list was read
        same_name = [f for f in all_foods() if names.key(f) == names.canon(name) or f["name"].lower() == name.lower()]
        food = min(same_name, key=preference({e["food"]["id"] for e in entries}), default={"name": name})
        FOODS["list"] = []
    food = {k: food[k] for k in ("id", "name", "plural_name") if k in food}
    last = last_time(entries, cfg).get(food.get("id"), {})
    values = {"place": "fridge", "basic": False, "amount": 1, "unit": "piece", "days": cfg["shelf_days"].get(names.key(food)), **last}
    if "days" in values and values["days"] and values["place"] != "freezer":
        values["expires"] = (today() + dt.timedelta(days=values["days"])).isoformat()
    values.update({k: req[k] for k in ("place", "basic", "amount", "unit", "expires") if k in req})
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


def undo(req):
    db = journal()
    row = db.execute("SELECT entry, text, before FROM log WHERE id = ? AND undone = 0", (int(req["log"]),)).fetchone()
    if not row:
        raise Refused("That change is already undone")
    entry, text, before = row
    newest = json.loads(db.execute("SELECT after FROM log WHERE entry = ? AND undone = 0 ORDER BY id DESC LIMIT 1", (entry,)).fetchone()[0])
    if not same(snapshot(api("GET", f"{ENTRIES}{entry}/")), newest):
        raise Refused("This entry was changed in Tandoor since, so undo would overwrite that")
    if before is None:
        api("DELETE", f"{ENTRIES}{entry}/")
    else:
        api("PATCH", f"{ENTRIES}{entry}/", writable(json.loads(before)))
    # undoing an older change also reverts the later ones on the same entry
    db.execute("UPDATE log SET undone = 1 WHERE entry = ? AND id >= ?", (entry, int(req["log"])))
    db.commit()
    return {"text": "Undone: " + text}


WRITES = {"/api/book": book, "/api/add": add, "/api/undo": undo,
          **{f"/api/{f.__name__}": (lambda req, f=f: f(config(), req)) for f in (week.plan, week.swap, week.save, week.discard, week.mark)}}
FILES = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript"), "/style.css": ("style.css", "text/css"),
         "/manifest.json": ("manifest.json", "application/manifest+json"), "/icon.png": ("icon.png", "image/png")}
CSP = "default-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; frame-ancestors 'none'"


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        for k, v in (("Content-Type", ctype), ("Content-Length", str(len(data))), ("Cache-Control", "no-cache"),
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
        if url.path == "/api/state":
            return self.run(state)
        if url.path == "/api/foods":
            return self.run(lambda: foods(urllib.parse.parse_qs(url.query).get("q", [""])[0][:64]))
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
            if not 0 < size <= 4096:
                raise ValueError
            req = json.loads(self.rfile.read(size))
            with LOCK:
                return fn(req)
        self.run(locked)


if __name__ == "__main__":
    ThreadingHTTPServer((os.environ.get("BIND", "127.0.0.1"), int(os.environ.get("PORT", "8110"))), Handler).serve_forever()
