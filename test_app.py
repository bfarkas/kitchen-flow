"""Checks booking, undo, food past its date and parallel bookings against an in-memory Tandoor."""
import copy, datetime as dt, json, os, tempfile, threading, time, unittest, urllib.parse, urllib.request
from http.server import ThreadingHTTPServer

from zoneinfo import ZoneInfo

import app, planner

HERE = os.path.dirname(os.path.abspath(__file__))
tmp = tempfile.mkdtemp()
os.environ.update(PLANNER_JSON=os.path.join(HERE, "planner.example.json"), JOURNAL=os.path.join(tmp, "j.db"))
TODAY = dt.date.today()
PLACES = [{"id": 1, "name": "Fridge", "is_freezer": False}, {"id": 2, "name": "Freezer", "is_freezer": True}, {"id": 3, "name": "Pantry", "is_freezer": False}]


class Fake:
    def __init__(self):
        self.foods = {1: {"id": 1, "name": "ham"}, 2: {"id": 2, "name": "flour"}}
        self.units = [{"id": 1, "name": "g"}, {"id": 2, "name": "piece"}, {"id": 3, "name": "package"}]
        self.entries = {}
        self.next = 10

    def entry(self, food, amount, expires=None, place=0, note="", unit=0, created=TODAY):
        self.next += 1
        self.entries[self.next] = {"id": self.next, "food": self.foods[food], "amount": amount, "unit": self.units[unit], "expires": expires,
                                   "note": note, "inventory_location": PLACES[place], "created_at": created.isoformat() + "T10:00:00"}
        return self.next

    def api(self, method, path, body=None):
        url = urllib.parse.urlsplit(path)
        parts = url.path.strip("/").split("/")[1:]
        if parts[0] == "inventory-entry":
            if method == "POST":
                eid = self.entry(1, 0)
                self.entries[eid].update(copy.deepcopy(body))
                self.foods.setdefault(body["food"].setdefault("id", len(self.foods) + 1), body["food"])
                return copy.deepcopy(self.entries[eid])
            eid = int(parts[1])
            if method == "DELETE":
                return self.entries.pop(eid) and None
            if method == "PATCH":
                time.sleep(0.01)  # widen the window for lost updates
                self.entries[eid].update(copy.deepcopy(body))
            return copy.deepcopy(self.entries[eid])
        if parts[0] == "food":
            if len(parts) > 1:
                return self.foods[int(parts[1])]
            q = urllib.parse.parse_qs(url.query)["query"][0].lower()
            return {"results": [f for f in self.foods.values() if q in f["name"]]}
        if parts[0] == "meal-plan":
            if method == "PATCH":
                self.plan.update(body)
            return copy.deepcopy(self.plan)
        if parts[0] == "recipe":
            return copy.deepcopy(self.recipe)
        if parts[0] == "cook-log":
            if method == "DELETE":
                self.logs = [c for c in self.logs if c["id"] != int(parts[1])]
            else:
                self.logs.append({**body, "id": len(self.logs) + 1})
            return None
        raise AssertionError(path)

    def pages(self, path):
        if "inventory-location" in path:
            return PLACES
        if "unit" in path:
            return self.units
        if "/food/" in path:
            return copy.deepcopy(list(self.foods.values()))
        if "meal-plan" in path:
            return [copy.deepcopy(self.plan)]
        if "cook-log" in path:
            return copy.deepcopy(self.logs)
        return copy.deepcopy(list(self.entries.values()))


class Stock(unittest.TestCase):
    def setUp(self):
        self.t = Fake()
        app.api, app.pages = self.t.api, self.t.pages
        planner.api = self.t.api
        app.FOODS["list"] = []
        if os.path.exists(os.environ["JOURNAL"]):
            os.remove(os.environ["JOURNAL"])

    def amount(self, eid):
        return float(self.t.entries[eid]["amount"])

    def test_each_button_books_and_undo_restores(self):
        eid = self.t.entry(1, 200, note="amount guessed")
        original = app.snapshot(self.t.entries[eid])
        for action in ("used", "half", "move", "good"):
            done = app.book({"id": eid, "action": action})
            self.assertNotEqual(app.snapshot(self.t.entries[eid]), original, action)
            app.undo({"log": done["log"]})
            self.assertEqual(app.snapshot(self.t.entries[eid]), original, action)

    def test_move_sets_place_and_date(self):
        eid = self.t.entry(1, 200)
        app.book({"id": eid, "action": "move"})
        e = self.t.entries[eid]
        self.assertEqual((e["inventory_location"]["id"], e["expires"]), (2, (TODAY + dt.timedelta(days=90)).isoformat()))

    def test_exact_amount_drops_the_guess_and_rejects_nonsense(self):
        eid = self.t.entry(1, 200, note="amount guessed; kind not given")
        app.book({"id": eid, "action": "edit", "place": "fridge", "amount": "150,5", "unit": "g", "expires": ""})
        self.assertEqual((self.amount(eid), self.t.entries[eid]["note"]), (150.5, "kind not given"))
        for bad in ("-1", "nan", "inf", "x"):
            with self.assertRaises(app.Refused):
                app.book({"id": eid, "action": "edit", "place": "fridge", "amount": bad, "unit": "g"})

    def test_undo_of_older_change_reverts_later_ones(self):
        eid = self.t.entry(1, 400)
        first = app.book({"id": eid, "action": "half"})
        second = app.book({"id": eid, "action": "half"})
        app.undo({"log": first["log"]})
        self.assertEqual(self.amount(eid), 400)
        with self.assertRaises(app.Refused):
            app.undo({"log": second["log"]})

    def test_undo_does_not_overwrite_a_change_made_in_tandoor(self):
        eid = self.t.entry(1, 400)
        done = app.book({"id": eid, "action": "half"})
        self.t.entries[eid]["amount"] = 50
        with self.assertRaises(app.Refused):
            app.undo({"log": done["log"]})
        self.assertEqual(self.amount(eid), 50)

    def test_add_fills_in_from_last_time_and_undo_removes(self):
        self.t.entry(1, 0, place=0, unit=0, expires=(TODAY - dt.timedelta(days=3)).isoformat(), created=TODAY - dt.timedelta(days=10))
        done = app.add({"food_id": 1})
        e = self.t.entries[done["entry"]]
        self.assertEqual((e["amount"], e["unit"]["name"], e["expires"]), (1, "g", (TODAY + dt.timedelta(days=7)).isoformat()))
        app.undo({"log": done["log"]})
        self.assertNotIn(done["entry"], self.t.entries)

    def test_ticking_known_foods_reads_the_food_list_once(self):
        reads, pages = [], app.pages
        app.pages = lambda path: reads.append(path) or pages(path)
        for name in ("flour", "ham"):
            app.add({"name": name, "place": "pantry", "basic": True})
        self.assertEqual(sum("/food/" in p for p in reads), 1)

    def test_a_tick_after_the_background_read_reads_nothing(self):
        app.read_foods()
        reads, pages = [], app.pages
        app.pages = lambda path: reads.append(path) or pages(path)
        app.add({"name": "flour", "place": "pantry", "basic": True})
        self.assertEqual(sum("/food/" in p for p in reads), 0)

    def test_add_to_another_place_dates_it_for_that_place(self):
        self.t.entry(1, 200, place=1)  # last time in the freezer
        e = self.t.entries[app.add({"food_id": 1, "place": "fridge"})["entry"]]
        days = app.config()["shelf_days"]["ham"]
        self.assertEqual((e["inventory_location"]["id"], e["expires"]), (1, (TODAY + dt.timedelta(days=days)).isoformat()))

    def test_basics(self):
        done = app.add({"name": "flour", "place": "pantry", "basic": True})
        eid = done["entry"]
        self.assertEqual(app.add({"food_id": 2, "place": "pantry", "basic": True})["entry"], eid)  # no second one
        app.book({"id": eid, "action": "out"})
        row = next(e for e in app.state()["entries"] if e["id"] == eid)
        self.assertEqual((row["basic"], row["state"], row["days"]), (True, "out", None))
        for state, at_home, to_buy in (("have", True, False), ("low", True, True), ("out", False, True)):
            app.book({"id": eid, "action": state})
            entries = self.t.pages("entry")
            stock = planner.stock_from(planner.Planner(app.config()), entries, TODAY)
            self.assertEqual(("flour" in stock, "flour" in planner.restock(entries)), (at_home, to_buy), state)

    def test_food_past_its_date_is_asked_and_not_planned_until_confirmed(self):
        eid = self.t.entry(1, 200, created=TODAY - dt.timedelta(days=30))  # no date: shelf life says it is past
        row = app.state()["entries"][0]
        self.assertTrue(row["days"] < 0 and row["estimated"])
        p = planner.Planner(app.config())
        self.assertEqual(planner.stock_from(p, self.t.pages("entry"), TODAY), {})
        app.book({"id": eid, "action": "good"})
        self.assertIn("ham", planner.stock_from(p, self.t.pages("entry"), TODAY))

    def test_german_and_english_names_are_one_food(self):
        self.t.foods[3] = {"id": 3, "name": "savoy cabbage"}
        for q in ("Wirsing", "savoy cabbage"):
            self.assertEqual([(h["food_id"], h["de"]) for h in app.foods(q)], [(3, "Wirsing")], q)
        eid = app.add({"name": "Wirsing"})["entry"]
        self.assertEqual(self.t.entries[eid]["food"]["id"], 3)

    def test_a_name_typed_in_the_app_is_stored_per_food(self):
        eid = self.t.entry(1, 200)
        app.book({"id": eid, "action": "edit", "place": "fridge", "amount": 200, "unit": "g", "de": "Kochschinken", "en": "ham"})
        self.assertEqual(app.state()["entries"][0]["de"], "Kochschinken")
        self.assertEqual([h["food_id"] for h in app.foods("kochsch")], [1])

    def test_two_phones_at_once_both_count_and_foreign_pages_are_refused(self):
        eid = self.t.entry(1, 400)
        server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        host = f"127.0.0.1:{server.server_port}"
        os.environ["ALLOWED_HOSTS"] = host
        app.Handler.log_message = lambda *a: None
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def post(**headers):
            req = urllib.request.Request(f"http://{host}/api/book", json.dumps({"id": eid, "action": "half"}).encode(), headers)
            try:
                return urllib.request.urlopen(req, timeout=10).status
            except urllib.error.HTTPError as e:
                return e.code

        try:
            both = [threading.Thread(target=post, kwargs={"X-Kitchen": "1"}) for _ in range(2)]
            [t.start() for t in both]
            [t.join() for t in both]
            self.assertEqual(self.amount(eid), 100)
            self.assertEqual(post(), 403)
            self.assertEqual(post(**{"X-Kitchen": "1", "Origin": "http://evil.example"}), 403)
            self.assertEqual(post(**{"X-Kitchen": "1", "Host": "evil.example"}), 403)
            self.assertEqual(self.amount(eid), 100)
        finally:
            server.shutdown()
            server.server_close()


class Delivery(unittest.TestCase):
    TEXT = "Kartoffeln; Möhren (gewaschen); Wirsing; kleine Rote Bete und/oder Herbstrüben weiß/pink; rote Zwiebeln mit Grün; Schwarzkohl; Zuckerhut Salat; PakChoi"
    setUp = Stock.setUp

    def test_the_example_is_recognised_saved_and_undone_as_a_whole(self):
        for i, name in enumerate(("potato", "carrot", "savoy cabbage", "beetroot", "Turnip", "red onion", "cavolo nero", "sugarloaf chicory", "pak choi"), 3):
            self.t.foods[i] = {"id": i, "name": name}
        items = app.read_delivery({"text": self.TEXT})["items"]
        self.assertEqual([x["food_id"] for x in items], list(range(3, 12)))
        self.assertTrue(all(x["known"] and x["guessed"] for x in items))
        self.assertEqual([x["either"] for x in items], [False] * 3 + [True, True] + [False] * 4)
        done = app.save_delivery({"items": items})
        self.assertEqual(len(self.t.entries), 9)
        self.assertTrue(all(e["note"].startswith("SoLaWi; amount guessed") for e in self.t.entries.values()))
        half = app.book({"id": min(self.t.entries), "action": "half"})
        with self.assertRaises(app.Refused):
            app.undo({"log": done["log"]})
        app.undo({"log": half["log"]})
        app.undo({"log": done["log"]})
        self.assertEqual((self.t.entries, app.state()["log"]), ({}, []))

    def test_unknown_items_amounts_and_no_half_checked_save(self):
        items = app.read_delivery({"text": "- 1,5 kg Schinken\n- Blubbergemüse\n2 Bund flour"})["items"]
        self.assertEqual([(x["known"], x["amount"], x["unit"], x["guessed"]) for x in items],
                         [(True, 1500.0, "g", False), (False, 1, "piece", True), (True, 2.0, "piece", False)])
        with self.assertRaises(app.Refused):
            app.save_delivery({"items": [items[0], {**items[1], "amount": "x"}]})
        self.assertEqual(self.t.entries, {})


class Cooked(unittest.TestCase):
    """A planned meal for two: 300 g ham, one stand-in (red onion for onion), a side of potato."""
    def setUp(self):
        Stock.setUp(self)
        t = self.t
        t.foods.update({3: {"id": 3, "name": "red onion"}, 4: {"id": 4, "name": "potato"}})
        self.ham_old = t.entry(1, 200, expires=(TODAY + dt.timedelta(days=1)).isoformat())
        self.ham_new = t.entry(1, 500, expires=(TODAY + dt.timedelta(days=9)).isoformat())
        self.onion = t.entry(3, 3, unit=1)
        self.potato = t.entry(4, 100)
        ing = lambda food, amount, unit: {"food": {"name": food}, "amount": amount, "unit": unit and {"name": unit}, "note": ""}
        t.recipe = {"id": 7, "name": "Stew", "servings": 2, "working_time": 20, "waiting_time": 0, "keywords": [],
                    "steps": [{"ingredients": [ing("ham", 300, "g"), ing("onion", 1, None), ing("salt", 1, "g"), ing("lime", 1, "piece")]}]}
        noon = dt.datetime.combine(TODAY, dt.time(12), ZoneInfo("Europe/Berlin")).isoformat()
        t.plan = {"id": 5, "recipe": {"id": 7, "name": "Stew"}, "servings": 2, "note": "[planner] score 1\n\nSide: potato 400 g",
                  "from_date": noon, "meal_type": {"name": "Dinner"}}
        t.logs = []

    def amounts(self):
        return [float(self.t.entries[i]["amount"]) for i in (self.ham_old, self.ham_new, self.onion, self.potato)]

    def request(self, **change):
        lines = app.meals_today()[0]["lines"]
        return {"meal": 5, "amounts": {str(l["id"]): change.get(str(l["id"]), l["take"]) for l in lines}}

    def test_cooking_takes_what_is_shown_once_and_undo_restores(self):
        meal = app.meals_today()[0]
        self.assertEqual([(l["id"], l["take"]) for l in meal["lines"]], [(self.ham_old, 200), (self.ham_new, 100), (self.onion, 1), (self.potato, 100)])
        self.assertEqual(([m["food"] for m in meal["missing"]], meal["lines"][2]["for"]), (["lime"], "onion"))
        req = self.request()
        done = app.cook(req)
        self.assertEqual(self.amounts(), [0, 400, 2, 0])
        self.assertEqual((len(self.t.logs), self.t.plan["note"].split("\n")[0]), (1, "[cooked]"))
        app.cook(req)  # second tap or second phone
        self.assertEqual((self.amounts(), len(self.t.logs)), ([0, 400, 2, 0], 1))
        self.assertTrue(app.meals_today()[0]["cooked"])
        app.undo({"log": done["log"]})
        self.assertEqual((self.amounts(), self.t.logs, self.t.plan["note"][:9]), ([200, 500, 3, 100], [], "[planner]"))
        self.assertFalse(app.meals_today()[0]["cooked"])

    def test_changed_amounts_never_go_below_zero(self):
        app.cook(self.request(**{str(self.ham_new): 9999, str(self.onion): 0}))
        self.assertEqual(self.amounts(), [0, 0, 3, 0])
        with self.assertRaises(app.Refused):
            app.undo({"log": 99})

    def test_stock_that_changed_since_it_was_shown_is_not_booked(self):
        req = self.request()
        app.book({"id": self.ham_old, "action": "used"})
        with self.assertRaises(app.Refused):
            app.cook(req)
        self.assertEqual(self.amounts(), [0, 500, 3, 100])

    def test_trying_again_after_a_failure_does_not_deduct_twice(self):
        req, real = self.request(), self.t.api
        for fail in range(1, 7):  # note, four entries, cook log: break at each write, after Tandoor saved it
            self.setUp()
            req, real = self.request(), self.t.api
            writes = []

            def flaky(method, path, body=None):
                out = real(method, path, body)
                if method != "GET":
                    writes.append(path)
                    if len(writes) == fail:
                        raise RuntimeError("connection lost")
                return out

            app.api = flaky
            with self.assertRaises(RuntimeError):
                app.cook(req)
            self.assertTrue(app.meals_today()[0]["pending"], fail)
            app.api = real
            app.cook(req)
            self.assertEqual((self.amounts(), len(self.t.logs)), ([0, 400, 2, 0], 1), fail)

    def test_undo_of_a_half_saved_meal(self):
        req, real = self.request(), self.t.api

        def fails_on_second_entry(method, path, body=None):
            if method == "PATCH" and path.endswith(f"/{self.ham_new}/"):
                raise RuntimeError("Tandoor is down")
            return real(method, path, body)

        app.api = fails_on_second_entry
        with self.assertRaises(RuntimeError):
            app.cook(req)
        app.api = real
        self.assertEqual(self.amounts(), [0, 500, 3, 100])
        app.undo({"log": app.meals_today()[0]["log"]})
        self.assertEqual(self.amounts(), [200, 500, 3, 100])

    def test_the_planner_does_not_take_a_cooked_meal_again(self):
        app.cook(self.request())
        byid = {7: planner.load_recipe(7)}
        p = planner.Planner(app.config())
        stock = planner.stock_from(p, self.t.pages("entry"), TODAY)
        left = p.plan([], stock, [], [planner.fixed_meal(self.t.plan, byid)])[1]
        self.assertEqual(left, stock)
        self.t.plan["note"] = "Side: potato 400 g"
        self.assertNotEqual(p.plan([], stock, [], [planner.fixed_meal(self.t.plan, byid)])[1], stock)


if __name__ == "__main__":
    unittest.main()
