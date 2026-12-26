"""Tandoor's shopping list: what the planned meals need beyond the stock, plus basics that are low or out.

The app only touches entries it wrote itself (table "shop" in the journal). Tandoor's own function is not used, it ignores amounts.
"""
import datetime as dt, math, re

import names, planner

SHOPPING = "/api/shopping-list-entry/"


def tables(db):
    db.execute("CREATE TABLE IF NOT EXISTS shop (id INTEGER PRIMARY KEY, unit TEXT, amount REAL)")  # entries the app wrote
    db.execute("CREATE TABLE IF NOT EXISTS put (id INTEGER PRIMARY KEY, log INTEGER)")  # purchases already in stock
    db.execute("CREATE TABLE IF NOT EXISTS shop_week (one INTEGER PRIMARY KEY, start TEXT)")
    return db


def round_up(amount, unit):
    whole = ("g", "ml", "package", "can")  # nobody sells half a pack
    return math.ceil(amount - 0.01) if unit in whole else math.ceil(amount * 2 - 0.01) / 2


def needed(cfg, meals, inventory, start, today):
    """{(food, unit): amount}. meals: [(date, meal plan entry, recipe)]; meals before start only use up stock."""
    p = planner.Planner(cfg)
    stock = planner.stock_from(p, inventory, today)
    total = {}
    for day, entry, r in sorted(meals, key=lambda m: (m[0], planner.meal_of(m[1]) != "lunch", m[1]["id"])):
        portions, buy = float(entry["servings"]) or cfg["portions"], []
        for ing in r["ings"]:  # one line at a time, so two lines of the same food add up
            used, missing = p.needs({**r, "ings": [ing]}, stock, portions)
            p.deduct(stock, used)
            buy += [(f, x, u) for f, (x, u) in missing.items()]
        if planner.is_mine(entry):
            side = planner.side_of(entry["note"])
            for f, grams in side.items():
                have = stock.get(f)
                if have and (have.get("basic") or have["grams"] is None):
                    continue
                take = min(grams, have["grams"]) if have else 0
                if have:
                    have["grams"] -= take
                if grams - take > cfg["shortage_tolerance"] * grams:
                    buy.append((f, grams - take, "g"))
            # the planner's "eggs as protein" is in the note's To buy line only
            line = re.search(r"^To buy: (.*)$", entry["note"] or "", re.M)
            if line and "eggs" in line[1].split(", ") and "eggs" not in {i["food"] for i in r["ings"]} | set(side):
                buy.append(("eggs", math.ceil(portions), "piece"))
        if day >= start:
            for f, x, u in buy:
                total[(f, u)] = total.get((f, u), 0) + x
    for f in {f for f, _ in total}:  # several units of one food: add up in grams where that is possible
        units = [u for g, u in total if g == f]
        grams = [p.grams(total[(f, u)], u, f) for u in units]
        if len(units) > 1 and all(g is not None for g in grams):
            for u in units:
                del total[(f, u)]
            total[(f, "g")] = sum(grams)
    for f in planner.restock(inventory):
        if not any(g == f for g, _ in total):
            total[(f, None)] = 0
    return total


def unit_of(e):
    return (e["unit"] or {}).get("name")


def less_bought(cfg, total, bought):
    """Take off what is already ticked in the shop but not yet in stock."""
    p, out = planner.Planner(cfg), dict(total)
    for e in bought:
        f, x, u = names.key(e["food"]), float(e["amount"]), unit_of(e)
        for key in [k for k in out if k[0] == f]:
            have = x if u == key[1] else p.grams(x, u, f) if key[1] == "g" else None
            if not x or not out[key]:
                del out[key]
            elif have is not None:
                out[key] -= have
                if out[key] <= 0.01:
                    del out[key]
    return out


def sync(db, api, entries, total, food, unit):
    """Make the app's own unticked entries match total. food(key) and unit(name) give Tandoor objects."""
    wrote = {i: (u, a) for i, u, a in db.execute("SELECT id, unit, amount FROM shop")}
    want = {k: round_up(x, k[1]) for k, x in total.items()}
    mine = [e for e in entries if e["id"] in wrote and not e["checked"]]
    edited = [e for e in mine if (unit_of(e), round(float(e["amount"]), 4)) != wrote[e["id"]]]
    for e in edited:  # changed in Tandoor: now the user's, and nothing is added next to it
        for key in [k for k in want if k[0] == names.key(e["food"])]:
            del want[key]
    for e in mine:
        if e in edited:
            continue
        key = (names.key(e["food"]), unit_of(e))
        if key in want and abs(want[key] - float(e["amount"])) < 0.001:
            del want[key]
        else:
            api("DELETE", f"{SHOPPING}{e['id']}/")
            db.execute("DELETE FROM shop WHERE id = ?", (e["id"],))
            db.commit()
    for (f, u), amount in sorted(want.items(), key=lambda x: (x[0][0], x[0][1] or "")):
        e = api("POST", SHOPPING, {"food": food(f), "unit": unit(u), "amount": amount})
        db.execute("INSERT OR REPLACE INTO shop VALUES (?,?,?)", (e["id"], unit_of(e), round(float(e["amount"]), 4)))
        db.commit()
    for i in set(wrote) - {e["id"] for e in entries}:  # gone from Tandoor
        db.execute("DELETE FROM shop WHERE id = ?", (i,))
    db.commit()
