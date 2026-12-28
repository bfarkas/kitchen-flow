"""Ingredient-driven meal planner on top of Tandoor.

Scores recipes against the stock, fills the wanted meals one by one and deducts what each uses.
Deterministic: same stock, recipes and settings give the same plan. Settings: planner.json.
Stock past its date is left out until someone confirms in the app that it is still good.
Foods match by ID, and German and English names count as the same food (names.py).

  python3 planner.py --start 2026-12-28                  show a plan, write nothing
  python3 planner.py --start 2026-12-28 --write          also save it to Tandoor's meal plan
  python3 planner.py --dinners Mon,Tue,Wed --lunches Sat  other meals than in the settings
  python3 planner.py --start 2026-12-28 --replan 2026-12-31,2027-01-01 --write   only these days, with other recipes
  python3 planner.py --selftest

--write replaces only entries whose note starts with "[planner]". Meals entered by hand stay, count
towards the fish/meat targets and use up stock. Meals marked cooked in the app
stay too, without using stock a second time. To keep a planned meal, delete "[planner]" from its note.
Tag a recipe in Tandoor with the keyword "would cook" to prefer it, or "would not cook" to never see it.
Tag it "Kids favorite" to prefer it even more (kids_favorite_bonus in planner.json).
"""
import argparse, datetime as dt, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

import names

HERE = os.path.dirname(os.path.abspath(__file__))
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MARK = "[planner]"
PICTURE = re.compile(r"/media/recipes/[\w-]+\.(jpe?g|png|webp|gif)")
COOKED = "[cooked]"  # set by the app: the food has left the stock already
KEPT = "[kept]"  # a planner meal that was moved or edited: it stays when the week is planned again
MY_NOTE = "\n\nMy note: "  # what the user wrote, after what the planner wrote
MEALS = ("breakfast", "lunch", "dinner")


class Planner:
    def __init__(self, cfg):
        self.c = cfg
        self.staples, self.veg, self.starch = set(cfg["staples"]), set(cfg["veg"]), set(cfg["starch"])

    def grams(self, amount, unit, food):
        """Weight in grams, or None when it cannot be told."""
        per = self.c["grams_per_piece"].get(food) if unit == "piece" else self.c["grams_per_unit"].get(unit)
        return amount * per if per and amount else None

    def group(self, r):
        foods = {i["food"] for i in r["ings"]}
        return next((g for g, members in self.c["groups"].items() if foods & set(members)), "veggie")

    def urgency(self, s, day):
        """1 = spoils within 3 days of the meal, 0 = keeps two weeks or longer."""
        left = (s["best_before"] - day).days
        return min(1, max(0, (14 - left) / 11))

    def needs(self, r, stock, portions):
        """Match ingredients to stock: what is used (food -> grams or None) and what must be bought."""
        used, buy, free = {}, {}, {f: s["grams"] for f, s in stock.items()}
        for i in r["ings"]:
            f = i["food"]
            if f in self.staples or i["optional"]:
                continue
            need = self.grams(i["amount"], i["unit"], f)
            need = need and need * portions / r["servings"]
            hit = next((x for x in [f] + self.c["stand_ins"].get(f, []) if x in free and (free[x] is None or free[x] > 1)), None)
            amount = i["amount"] * portions / r["servings"]
            if hit:
                have = free[hit]
                take = need if have is None or need is None else min(need, have)
                if take is not None and have is not None:
                    free[hit] = have - take
                used[hit] = None if take is None and hit not in used else (used.get(hit) or 0) + (take or 0)
                if need is None or have is None or need - take <= self.c["shortage_tolerance"] * need:
                    continue
                buy[f] = (need - take, "g")
            else:
                buy[f] = (amount, i["unit"])
        return used, buy

    def score(self, r, stock, day, portions, prev_starch=frozenset()):
        c, w = self.c, self.c["weights"]
        used, buy = self.needs(r, stock, portions)
        # one 80 g veg portion per person counts as full use of an ingredient
        share = {f: 0.25 if g is None else min(1, g / portions / 80) for f, g in used.items()}
        foods = {i["food"] for i in r["ings"]}
        starch = foods & self.starch
        veg_g = sum(self.grams(i["amount"], i["unit"], i["food"]) or 0 for i in r["ings"] if i["food"] in self.veg) / r["servings"]
        weekend = day.weekday() >= 5
        t = r["minutes"]
        parts = {
            "solawi": min(1, sum(share[f] for f in used if stock[f]["solawi"]) / 2),
            "spoils_soon": min(1, sum(share[f] * self.urgency(stock[f], day) for f in used) / 2),
            "few_purchases": max(0, 1 - len(buy) / c["purchases_zero_points_at"]),
            "time": 1 if t <= 20 else 0.7 if t <= 30 else 0.3 if t <= 45 else 0,
            "complete_plate": (bool(starch) + (veg_g >= c["veg_grams_per_portion"]) + (self.group(r) != "veggie" or bool(foods & set(c["other_protein"])))) / 3,
        }
        weight = {k: w["time_weekend" if weekend else "time_weekday"] if k == "time" else w[k] for k in parts}
        total = 100 * sum(parts[k] * weight[k] for k in parts) / sum(weight.values())
        if starch & prev_starch:
            total -= c["same_starch_penalty"]
        if c["yes_keyword"] in r["keywords"]:
            total += c["would_cook_bonus"]
        if c["kids_keyword"].lower() in (k.lower() for k in r["keywords"]):
            total += c["kids_favorite_bonus"]
        total -= c["hard_to_buy_penalty"] * len(set(buy) & set(c["hard_to_buy"]))
        return {"total": total, "used": used, "buy": buy, "starch": starch, "veg_g": veg_g, "parts": parts}

    def full_meal(self, r):
        """Only meat or fish without potatoes, rice or the like needs a side. Bread or flour in it is a coating."""
        foods = {i["food"] for i in r["ings"]}
        words = r"\b(%s)(s|es)?\b" % "|".join(map(re.escape, self.c["full_meal_words"]))
        return (self.group(r) == "veggie" or bool(foods & ((self.starch - set(self.c["coating"])) | set(self.c["filling"])))
                or bool(re.search(words, " ".join([r["name"], *r["keywords"]]), re.I)))

    def sides(self, r, s, stock, portions):
        """{food: grams} of the side dish, or nothing for a full meal. What the stock lacks is added to s["buy"]."""
        if self.full_meal(r):
            return {}
        foods = {i["food"] for i in r["ings"]}
        d = next(d for d in self.c["side_dishes"] if "with" not in d or foods & set(d["with"]))
        f, g = d["food"], d["grams"] * portions
        have = stock[f]["grams"] if f in stock else 0
        if have is not None and g - have > self.c["shortage_tolerance"] * g:
            s["buy"][f] = (g - have, "g")
        return {f: g}

    def deduct(self, stock, used):
        for f, g in used.items():
            if g and f in stock and stock[f]["grams"] is not None:
                stock[f]["grams"] = max(0, stock[f]["grams"] - g)

    def plan(self, recipes, stock, slots, fixed=(), recent=()):
        """slots: [(date, meal)]; fixed: [(date, meal, recipe, portions, side)] that stay as they are."""
        stock = {f: dict(s) for f, s in stock.items()}
        portions, n = self.c["portions"], len(slots) + sum(x[1] != "breakfast" for x in fixed)
        target = {k: int(v * n / 7 + 0.5) for k, v in self.c["per_7_meals"].items()}
        kind = lambda g: g if g in ("fish", "veggie") else "meat"
        count, meats, taken, out = {"fish": 0, "meat": 0, "veggie": 0}, {}, set(recent), []
        for _, at, r, p, side in fixed:
            if at != "breakfast":  # breakfast does not count towards the fish and meat targets
                g = self.group(r); count[kind(g)] += 1; meats[g] = meats.get(g, 0) + 1
            taken.add(r["name"])
            self.deduct(stock, self.needs(r, stock, p)[0])
            self.deduct(stock, side)
        prev_kind, prev_starch = None, frozenset()
        for k, (day, meal) in enumerate(slots):
            owed = {x: max(0, target[x] - count[x]) for x in target}
            must = sum(owed.values()) >= len(slots) - k
            def allowed(r, strict):
                g = self.group(r); x = kind(g)
                if g in self.c["skip_groups"] or self.c["no_keyword"] in r["keywords"] or r["name"] in taken or set(r["keywords"]) & set(self.c["exclude_keywords"][meal]):
                    return False
                if day.weekday() < 5 and r["minutes"] > self.c["max_minutes_weekday"]:
                    return False
                if x == "veggie":
                    return not must
                if not owed[x] or (x == "meat" and strict and meats.get(g, 0) >= -(-target["meat"] // 3)):
                    return False
                return not (strict and x == prev_kind)
            pool = [r for r in recipes if allowed(r, True)] or [r for r in recipes if allowed(r, False)]
            if not pool:
                out.append((day, meal, None, None, {})); continue
            scored = [(self.score(r, stock, day, portions, prev_starch), r) for r in pool]
            s, r = min(scored, key=lambda x: (-round(x[0]["total"], 6), x[1]["name"]))
            self.deduct(stock, s["used"])
            side = self.sides(r, s, stock, portions)
            self.deduct(stock, side)
            g = self.group(r); prev_kind = kind(g); prev_starch = frozenset(s["starch"] | (set(side) & self.starch))
            count[prev_kind] += 1; meats[g] = meats.get(g, 0) + 1; taken.add(r["name"])
            out.append((day, meal, r, s, side))
        return out, stock, target


# --- Tandoor -----------------------------------------------------------------
def api(method, path, body=None):
    req = urllib.request.Request(os.environ.get("TANDOOR_URL", "http://127.0.0.1:8100") + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {token()}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {path} -> {e.code}: {e.read()[:300]!r}")


def token():
    if "TANDOOR_API_TOKEN" not in os.environ:
        for line in open(os.path.join(HERE, ".env")):
            if line.startswith("TANDOOR_API_TOKEN="):
                os.environ["TANDOOR_API_TOKEN"] = line.split("=", 1)[1].strip().strip("'\"")
    return os.environ["TANDOOR_API_TOKEN"]


def pages(path):
    out, page, sep = [], 1, "&" if "?" in path else "?"
    while True:
        r = api("GET", f"{path}{sep}page={page}&page_size=100")
        out += r["results"]
        if not r["next"]:
            return out
        page += 1


def picture(url):
    """The path of a recipe picture, which the app passes on from Tandoor; None for anything else."""
    path = urllib.parse.urlsplit(url or "").path
    return path if PICTURE.fullmatch(path) else None


CACHE = {}  # recipe id -> (what the recipe list said about it, when it was read, the recipe)


def all_recipes(max_age=7200):
    """Every recipe. One is read again when the list says it changed, or once it is too old (a food may have been renamed)."""
    def stamp(x):
        return x.get("updated_at") and (x["updated_at"], str(x.get("keywords")))

    def get(x):
        had = CACHE.get(x["id"])
        if had and stamp(x) and had[0] == stamp(x) and time.monotonic() - had[1] < max_age:
            return dict(had[2])
        r = load_recipe(x["id"])
        CACHE[x["id"]] = (stamp(x), time.monotonic(), r)
        return dict(r)
    with ThreadPoolExecutor(6) as ex:
        return list(ex.map(get, pages("/api/recipe/")))


def load_recipe(rid):
    r = api("GET", f"/api/recipe/{rid}/")
    return {"id": r["id"], "name": r["name"], "servings": r["servings"] or 1, "minutes": (r["working_time"] or 0) + (r["waiting_time"] or 0),
            "keywords": [k["name"] for k in r["keywords"]], "picture": picture(r.get("image")),
            "ings": [{"food": names.key(i["food"]), "amount": float(i["amount"]), "unit": (i["unit"] or {}).get("name"), "optional": "optional" in (i["note"] or "")}
                     for s in r["steps"] for i in s["ingredients"] if i["food"]]}


def is_basic(e):
    """Basics (have / low / out) carry no real amount and no date."""
    return (e["note"] or "").startswith("basic")


def best_before(e, cfg):
    """(date, how): "set" in Tandoor, "estimated" from shelf life, or "none" (nobody knows)."""
    if e["expires"]:
        return dt.date.fromisoformat(e["expires"][:10]), "set"
    frozen = e["inventory_location"].get("is_freezer")
    days = 365 if frozen else cfg["shelf_days"].get(names.key(e["food"]))
    if is_basic(e) or days is None:
        return dt.date.fromisoformat(e["created_at"][:10]) + dt.timedelta(days=365), "none"
    return dt.date.fromisoformat(e["created_at"][:10]) + dt.timedelta(days=days), "estimated"


def stock_from(p, entries, today):
    stock = {}
    for e in entries:
        f = names.key(e["food"])
        best, how = best_before(e, p.c)
        if float(e["amount"]) <= 0 or (how != "none" and best < today):
            continue
        g = None if is_basic(e) else p.grams(float(e["amount"]), (e["unit"] or {}).get("name"), f)
        s = stock.setdefault(f, {"grams": 0, "best_before": best, "solawi": False})
        s["grams"] = None if g is None or s["grams"] is None else s["grams"] + g
        s["best_before"] = min(s["best_before"], best)
        s["solawi"] |= (e["note"] or "").startswith("SoLaWi")
        if is_basic(e):
            s["basic"] = True
    return stock


def restock(entries):
    """Basics that are running low or out: these go on the shopping list."""
    level = {}
    for e in entries:
        if is_basic(e):
            f = names.key(e["food"])
            level[f] = max(level.get(f, 0), float(e["amount"]))
    return {f for f, amount in level.items() if amount < 1}


def split_note(note):
    """(cooked mark, what the planner wrote, what the user wrote)."""
    rest, head = note or "", ""
    if rest.startswith(COOKED):
        head, rest = COOKED + "\n", rest[len(COOKED):].removeprefix("\n")
    if rest.startswith((MARK, KEPT)) or "\nTo buy: " in rest:
        system, _, mine = rest.partition(MY_NOTE)
        return head, system, mine
    return head, "", rest


def join_note(head, system, mine):
    return head + (system + (MY_NOTE + mine if mine else "") if system else mine)


def keep_note(head, system, mine):
    """The note of a planner meal the user has touched: no longer replaced by planning again."""
    return join_note(head, system.replace(MARK, KEPT, 1) if system.startswith(MARK) else system, mine)


def side_of(note):
    line = re.search(r"^Side: (.*)$", (note or "").split(MY_NOTE)[0], re.M)
    return {names.canon(f): float(g) for f, g in re.findall(r"([^,]+?) (\d+) g(?:, |$)", line[1])} if line else {}


def is_cooked(e):
    return (e["note"] or "").startswith(COOKED)


def fixed_meal(e, byid):
    """A meal that stays in the plan. A cooked one still counts for targets and repeats, but takes no stock again."""
    done = is_cooked(e)
    return (day_of(e), meal_of(e), byid[e["recipe"]["id"]],
            0 if done else float(e["servings"]), {} if done else side_of(e["note"]))


def fmt(amount, unit):
    if not amount:
        return ""
    return f" {amount:.0f} {unit}" if unit in ("g", "ml") else f" {round(amount * 2 + 0.49) / 2:g} {unit or ''}".rstrip()


def day_of(e):
    return dt.datetime.fromisoformat(e["from_date"]).astimezone(ZoneInfo("Europe/Berlin")).date()


def meal_of(e):
    return e["meal_type"]["name"].lower()


def is_mine(e):
    """A meal plan entry the planner wrote; everything else was entered by hand."""
    return (e["note"] or "").startswith(MARK)


def week(cfg, start, days=7):
    """What Tandoor holds for a period: the recipes, its meal plan entries, and what was cooked just before."""
    recipes = all_recipes()
    byid = {r["id"]: r for r in recipes}
    dates = [start + dt.timedelta(days=i) for i in range(days)]
    since = start - dt.timedelta(days=cfg["no_repeat_days"])
    entries = pages(f"/api/meal-plan/?from_date={since}&to_date={dates[-1]}")
    cooked = lambda e: e["recipe"] and e["recipe"]["id"] in byid
    return {"recipes": recipes, "byid": byid, "dates": dates, "inside": [e for e in entries if day_of(e) in dates],
            "recent": {byid[e["recipe"]["id"]]["name"] for e in entries if cooked(e) and day_of(e) < start}}


def propose(cfg, w, inventory, replan=()):
    """Plan the open meals of a week(). Writes nothing."""
    byid, inside = w["byid"], w["inside"]
    mine = [e for e in inside if is_mine(e) and (not replan or day_of(e) in replan)]
    others = [e for e in inside if e not in mine]
    fixed = [fixed_meal(e, byid) for e in others if e["recipe"] and e["recipe"]["id"] in byid]
    taken = {(day_of(e), meal_of(e)) for e in others}  # also a hand entry without a recipe keeps its slot
    slots = [(d, m) for d in w["dates"] for m in ("lunch", "dinner")
             if DAYS[d.weekday()] in cfg["meals"][m] and (not replan or d in replan) and (d, m) not in taken]
    recent = set(w["recent"])
    if replan:  # replanned days get other recipes
        recent |= {byid[e["recipe"]["id"]]["name"] for e in mine if e["recipe"] and e["recipe"]["id"] in byid}
    p = Planner(cfg)
    result, left, target = p.plan(w["recipes"], stock_from(p, inventory, dt.date.today()), slots, fixed, recent)
    return {"result": result, "left": left, "target": target, "slots": slots, "fixed": fixed, "mine": mine}


def dish_of(cfg, food):
    """How a side is cooked: "as mash or wedges" for potato."""
    return next((d["dish"] for d in cfg["side_dishes"] if d["food"] == food), "")


def note_of(cfg, score, uses, side, buy):
    extra = ", ".join(f + fmt(g, "g") for f, g in side.items())
    serve = "".join(f"\n\nServe the {f} {dish_of(cfg, f)}" for f in side if dish_of(cfg, f))
    return f"{MARK} score {score:.0f}\n\nFrom stock: {', '.join(uses) or 'nothing'}\n\nSide: {extra or 'none'}{serve}\n\nTo buy: {', '.join(buy) or 'nothing'}"


def shopping_list(buys, inventory):
    """[(food, amount, unit)] for the meals' purchases, then the basics that are low or out."""
    total = {}
    for buy in buys:
        for f, (amt, unit) in buy.items():
            total[(f, unit)] = total.get((f, unit), 0) + amt
    rows = [(f, x, u) for (f, u), x in sorted(total.items(), key=lambda x: (x[0][0], x[0][1] or ""))]
    return rows + [(f, 0, None) for f in sorted(restock(inventory) - {f for f, _ in total})]


def save(cfg, old, meals):
    """Remove the entries in old and add meals: [(date, meal, recipe, note)]."""
    types = {t["name"].lower(): t for t in pages("/api/meal-type/")}
    for e in old:
        api("DELETE", f"/api/meal-plan/{e['id']}/")
    for day, meal, r, note in meals:
        if meal not in types:
            types[meal] = api("POST", "/api/meal-type/", {"name": meal.capitalize(), "time": cfg["meal_times"][meal]})
        when = dt.datetime.combine(day, dt.time.fromisoformat(cfg["meal_times"][meal]), ZoneInfo("Europe/Berlin")).isoformat()
        api("POST", "/api/meal-plan/", {"recipe": {"id": r["id"], "name": r["name"]}, "servings": cfg["portions"], "title": "", "note": note,
                                        "from_date": when, "to_date": when, "meal_type": types[meal]})


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--start", type=dt.date.fromisoformat, default=dt.date.today() + dt.timedelta(days=1))
    a.add_argument("--days", type=int, default=7)
    a.add_argument("--dinners"); a.add_argument("--lunches")
    a.add_argument("--replan", type=lambda s: {dt.date.fromisoformat(x) for x in s.split(",")}, default=set())
    a.add_argument("--write", action="store_true"); a.add_argument("--selftest", action="store_true")
    a = a.parse_args()
    cfg = json.load(open(os.path.join(HERE, "planner.json")))
    if a.selftest:
        return selftest(cfg)
    for meal, days in (("dinner", a.dinners), ("lunch", a.lunches)):
        if days is not None:
            cfg["meals"][meal] = [d for d in days.split(",") if d]
        if bad := set(cfg["meals"][meal]) - set(DAYS):
            raise SystemExit(f"unknown day(s) for {meal}: {', '.join(sorted(bad))}; use {', '.join(DAYS)}")
    w = week(cfg, a.start, a.days)
    if a.replan - set(w["dates"]):
        raise SystemExit("--replan has days outside the planned period")
    inventory = pages("/api/inventory-entry/?empty=true")  # empty ones too: a basic that is out
    plan = propose(cfg, w, inventory, a.replan)
    result, left, target, p = plan["result"], plan["left"], plan["target"], Planner(cfg)

    print(f"{len(w['recipes'])} recipes, {len(plan['slots'])} meals to plan, {len(plan['fixed'])} kept, {cfg['portions']} portions; target fish {target['fish']}, meat {target['meat']}\n")
    meals = []
    for day, meal, r, s, side in result:
        if not r:
            print(f"{day:%a %d %b} {meal}: nothing fits"); continue
        uses, buy = sorted(s["used"]), sorted(s["buy"])
        extra = ", ".join(f + fmt(g, "g") for f, g in side.items())
        print(f"{day:%a %d %b} {meal:6} {s['total']:3.0f}  {r['name']} ({r['minutes']} min, {p.group(r)})\n      uses: {', '.join(uses) or 'nothing'}\n      side: {extra or '-'}\n      buy:  {', '.join(buy) or 'nothing'}")
        meals.append((day, meal, r, note_of(cfg, s["total"], uses, side, buy)))
    rows = [f + fmt(x, u) for f, x, u in shopping_list([x[3]["buy"] for x in result if x[2]], inventory)]
    print(f"\nShopping, {len(rows)} items:", "; ".join(rows) or "nothing")
    print("SoLaWi left:", ", ".join(f"{f} {s['grams']:.0f} g" for f, s in sorted(left.items()) if s["solawi"] and s["grams"] and s["grams"] > 1) or "nothing")

    if a.write:
        save(cfg, plan["mine"], meals)
        print(f"\nwritten: {len(meals)} meals, replaced {len(plan['mine'])} earlier planner entries")


def selftest(cfg):
    p, mon = Planner(cfg), dt.date(2026, 12, 28)
    rec = lambda name, minutes, *ings: {"id": 0, "name": name, "servings": 2, "minutes": minutes, "keywords": [], "ings": [{"food": f, "amount": a, "unit": u, "optional": False} for f, a, u in ings]}
    item = lambda g, days, sol: {"grams": g, "best_before": mon + dt.timedelta(days=days), "solawi": sol}
    stock = {"carrot": item(500, 40, True), "ham": item(500, 1, False), "cavolo nero": item(300, 40, True), "potato": item(5000, 40, True)}
    # shortage is bought, stand-in is used, staples never count
    used, buy = p.needs(rec("a", 20, ("carrot", 1000, "g"), ("kale", 100, "g"), ("salt", 1, "tsp"), ("lime", 1, "piece")), stock, 2)
    assert used == {"carrot": 500, "cavolo nero": 100} and buy == {"carrot": (500, "g"), "lime": (1, "piece")}, (used, buy)
    # spoiling food and SoLaWi produce weigh the same
    a, b = (p.score(rec("x", 20, (f, 160, "g")), stock, mon, 2)["parts"] for f in ("carrot", "ham"))
    assert a["solawi"] == b["spoils_soon"] > 0 and cfg["weights"]["solawi"] == cfg["weights"]["spoils_soon"]
    # a slow dish loses more on a weekday than at the weekend
    gap = lambda d: p.score(rec("q", 15, ("carrot", 160, "g")), stock, d, 2)["total"] - p.score(rec("s", 60, ("carrot", 160, "g")), stock, d, 2)["total"]
    assert gap(mon) > gap(mon + dt.timedelta(days=5)) > 0
    # targets: 7 meals -> 1 fish, 2 different meats, never two meat meals in a row, no repeats, same result twice
    pool = [rec(f"{f} {i}", 20, (f, 200, "g")) for f in ("salmon", "chicken", "pork", "beef", "eggs", "tofu") for i in range(5)]
    slots = [(mon + dt.timedelta(days=i), "dinner") for i in range(7)]
    plan = p.plan(pool, stock, slots)[0]
    g = [p.group(x[2]) for x in plan]
    assert g.count("fish") == 1 and sum(x in ("poultry", "pork", "beef") for x in g) == 2 and len(set(x[2]["name"] for x in plan)) == 7, g
    meat = [x in ("poultry", "pork", "beef") for x in g]
    assert not any(m and n for m, n in zip(meat, meat[1:])) and len({x for x, m in zip(g, meat) if m}) == 2, g
    assert plan == p.plan(pool, stock, slots)[0]
    # a meal entered by hand counts towards the target
    kept = p.plan(pool, stock, slots[1:], fixed=[(mon, "dinner", pool[0], 2, {"potato": 400})])[0]
    assert "fish" not in [p.group(x[2]) for x in kept]
    # a side dish goes with meat or fish only, never with a full meal; what is missing is bought
    side = lambda r, have=stock: (lambda s: (p.sides(r, s, have, 2), s["buy"]))(p.score(r, have, mon, 2))
    named = lambda name, *ings: rec(name, 20, *ings)
    pork, tuna = ("pork", 250, "g"), ("tinned tuna", 200, "g")
    potato, rice = p.c["side_dishes"][-1], p.c["side_dishes"][0]
    assert potato["food"] == "potato" and side(named("Escalope", ("ham", 200, "g"), ("bread", 100, "g")))[0] == {"potato": 2 * potato["grams"]}
    for full in (named("Tuna", tuna, ("pasta", 300, "g")), named("Pork stew", pork), named("Fish curry", tuna), named("Omelette", ("eggs", 4, "piece")), named("Rice bowl", ("carrot", 400, "g"), ("rice", 150, "g"))):
        assert side(full)[0] == {}, full["name"]
    assert side(named("Chop", ("ham", 200, "g")), {"ham": stock["ham"]}) == ({"potato": 2 * potato["grams"]}, {"potato": (2 * potato["grams"], "g")})
    assert side(named("Strips", ("ham", 200, "g"), (rice["with"][0], 2, "tbsp")))[0] == {rice["food"]: 2 * rice["grams"]}
    assert side_of(note_of(cfg, 5, [], {"potato": 400}, [])) == {"potato": 400} and potato["dish"] in note_of(cfg, 5, [], {"potato": 400}, [])
    # skipped groups are never picked
    assert "lamb" not in [p.group(x[2]) for x in p.plan(pool + [rec("lamb", 5, ("lamb", 200, "g"), ("carrot", 400, "g"), ("ham", 200, "g"))], stock, slots)[0]]
    # known dishes gain, hard-to-buy ingredients cost, "would not cook" is never picked
    base, tagged = rec("t", 20, ("smoked mackerel fillets", 200, "g")), rec("t", 20, ("smoked mackerel fillets", 200, "g"))
    tagged["keywords"] = [cfg["yes_keyword"]]
    pts = lambda x, c=cfg: Planner(c).score(x, stock, mon, 2)["total"]
    assert abs(pts(tagged) - pts(base) - cfg["would_cook_bonus"]) < 1e-9 and pts(base) < pts(base, {**cfg, "hard_to_buy": []})
    # a kids' favourite ranks higher than the same recipe without the tag, however the tag is capitalised
    loved = {**base, "keywords": [cfg["kids_keyword"].upper()]}
    assert cfg["kids_favorite_bonus"] > 0 and abs(pts(loved) - pts(base) - cfg["kids_favorite_bonus"]) < 1e-9
    no = {**plan[0][2], "keywords": [cfg["no_keyword"]]}
    assert no["name"] not in [x[2]["name"] for x in p.plan([no if x["name"] == no["name"] else x for x in pool], stock, slots)[0]]
    assert side_of("[planner] score 5\n\nSide: savoy cabbage 300 g, edamame 200 g\n\nTo buy: x") == {"savoy cabbage": 300, "edamame": 200} and side_of("Side: none") == {}
    # food past its date is not planned; a new date ("still good") brings it back
    entry = lambda expires: {"food": {"name": "Ham"}, "amount": "200", "unit": {"name": "g"}, "expires": expires, "note": "", "created_at": "2026-12-01T10:00:00",
                             "inventory_location": {"is_freezer": False}}
    assert stock_from(p, [entry("2026-12-27")], mon) == {} and stock_from(p, [entry("2026-12-30")], mon)["ham"]["grams"] == 200
    # a German and an English name are one food, in stock and in a recipe
    wirsing = {"food": {"name": "Wirsing"}, "amount": "500", "unit": {"name": "g"}, "expires": "2027-01-30", "note": "", "created_at": "2026-12-01T10:00:00",
               "inventory_location": {"is_freezer": False}}
    have = stock_from(p, [wirsing], mon)
    assert p.needs(rec("w", 20, (names.key({"name": "savoy cabbage"}), 300, "g")), have, 2) == ({"savoy cabbage": 300}, {}), have
    # a basic has three states: have it (at home), running low (at home and to buy), out (to buy)
    basic = lambda food, amount: {"food": {"name": food}, "amount": amount, "unit": None, "expires": None, "note": "basic", "created_at": "2026-12-01T10:00:00",
                                  "inventory_location": {"is_freezer": False}}
    three = [basic("rice", 1), basic("pasta", 0.25), basic("mustard", 0)]
    have = stock_from(p, three, mon)
    assert set(have) == {"rice", "pasta"} and restock(three) == {"pasta", "mustard"}, have
    assert p.needs(rec("b", 20, ("rice", 150, "g"), ("mustard", 1, "tbsp")), have, 2)[1] == {"mustard": (1, "tbsp")}
    assert side(named("Strips", ("ham", 200, "g"), (rice["with"][0], 2, "tbsp")), {"ham": stock["ham"], "rice": have["rice"]})[1].get("rice") is None
    # stock never goes negative
    assert all(s["grams"] >= 0 for s in p.plan(pool, stock, slots)[1].values())
    print("selftest ok")


if __name__ == "__main__":
    main()
