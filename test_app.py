"""Checks booking, undo, food past its date and parallel bookings against an in-memory Tandoor."""
import copy, datetime as dt, json, os, tempfile, threading, time, unittest, urllib.parse, urllib.request
from http.server import ThreadingHTTPServer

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
        raise AssertionError(path)

    def pages(self, path):
        if "inventory-location" in path:
            return PLACES
        if "unit" in path:
            return self.units
        if "/food/" in path:
            return copy.deepcopy(list(self.foods.values()))
        return copy.deepcopy(list(self.entries.values()))


class Stock(unittest.TestCase):
    def setUp(self):
        self.t = Fake()
        app.api, app.pages = self.t.api, self.t.pages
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


if __name__ == "__main__":
    unittest.main()
