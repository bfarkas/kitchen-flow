"""Shopping list and Put away against an in-memory Tandoor: adding up, replanning, putting away twice, undo."""
import copy, datetime as dt, unittest

import app, planner, shop
import test_app  # also points config and journal at test files
from test_app import TODAY


class ShopFake(test_app.Fake):
    def __init__(self):
        super().__init__()
        self.shopping, self.meals, self.recipes = {}, [], {}

    def api(self, method, path, body=None):
        parts = path.split("?")[0].strip("/").split("/")[1:]
        if parts[0] == "recipe":
            return self.recipes[int(parts[1])]
        if parts[0] != "shopping-list-entry":
            return super().api(method, path, body)
        if method == "POST":
            self.next += 1
            self.shopping[self.next] = {"id": self.next, "checked": False, **copy.deepcopy(body)}
            return copy.deepcopy(self.shopping[self.next])
        if method == "DELETE":
            return self.shopping.pop(int(parts[1])) and None
        return copy.deepcopy(self.shopping[int(parts[1])])

    def pages(self, path):
        if "shopping-list-entry" in path:
            return copy.deepcopy(list(self.shopping.values()))
        if "meal-plan" in path:
            return self.meals
        return super().pages(path)

    def meal(self, day, *ings):
        rid = len(self.recipes) + 1
        self.recipes[rid] = {"id": rid, "name": f"r{rid}", "servings": 2, "working_time": 20, "waiting_time": 0, "keywords": [],
                             "steps": [{"ingredients": [{"food": self.foods[f], "amount": a, "unit": {"name": "g"}, "note": ""} for f, a in ings]}]}
        self.meals.append({"id": rid, "recipe": {"id": rid}, "servings": 2, "note": "", "meal_type": {"name": "Dinner"},
                           "from_date": f"{TODAY + dt.timedelta(days=day)}T18:30:00+01:00"})

    def listed(self):
        return sorted((e["food"]["name"], e["amount"], (e["unit"] or {}).get("name")) for e in self.shopping.values() if not e["checked"])


class Shop(unittest.TestCase):
    def setUp(self):
        test_app.Stock.setUp(self)
        self.t = t = ShopFake()
        app.api, app.pages = planner.api, planner.pages = t.api, t.pages
        t.meal(1, (1, 200), (1, 100))
        t.meal(2, (1, 100), (2, 500))

    def write(self):
        app.shopping(app.config(), TODAY)

    def test_amounts_add_up_and_stock_is_subtracted(self):
        self.t.entry(1, 150, expires=(TODAY + dt.timedelta(days=20)).isoformat())
        self.write()
        self.assertEqual(self.t.listed(), [("flour", 500, "g"), ("ham", 250, "g")])

    def test_replanning_keeps_hand_entries_and_makes_no_duplicates(self):
        hand = self.t.api("POST", "/api/shopping-list-entry/", {"food": self.t.foods[2], "unit": None, "amount": 1})["id"]
        self.write()
        ids = set(self.t.shopping)
        self.write()
        self.assertEqual(set(self.t.shopping), ids)
        del self.t.meals[1]
        self.write()
        self.assertEqual(self.t.listed(), [("flour", 1, None), ("ham", 300, "g")])
        self.assertIn(hand, self.t.shopping)
        ham = next(e for e in self.t.shopping.values() if e["food"]["name"] == "ham")
        ham["amount"] = 50  # changed in Tandoor: theirs now, and no second ham line
        self.write()
        self.assertEqual(self.t.listed(), [("flour", 1, None), ("ham", 50, "g")])

    def test_a_cooked_meal_needs_nothing(self):
        self.t.meals[1]["note"] = planner.COOKED
        self.write()
        self.assertEqual(self.t.listed(), [("ham", 300, "g")])

    def test_put_away_once_and_undo(self):
        self.write()
        for e in self.t.shopping.values():
            e["checked"] = True
        self.write()  # ticked but not yet in stock: not listed again
        self.assertEqual(self.t.listed(), [])
        items = app.bought(app.config())
        self.assertEqual([(i["food"], i["amount"], i["unit"], i["place"]) for i in items], [("flour", 500, "g", "fridge"), ("ham", 400, "g", "fridge")])
        done = app.put_away({"items": items})
        self.assertEqual(app.put_away({"items": items}), {"text": "Already put away"})
        self.assertEqual(sorted(e["amount"] for e in self.t.entries.values()), [400, 500])
        self.assertEqual(app.bought(app.config()), [])
        app.undo({"log": done["log"]})
        self.assertEqual((self.t.entries, len(app.bought(app.config()))), ({}, 2))

    def test_packs_and_cans_are_bought_whole(self):
        self.assertEqual([shop.round_up(1.25, u) for u in ("package", "can", "piece", "g")], [2, 2, 1.5, 2])

    def test_a_basic_that_is_low_goes_on_the_list_and_comes_back_as_have(self):
        self.t.meals.clear()
        eid = self.t.entry(2, 1, note="basic", place=2)
        app.book({"id": eid, "action": "low"})
        self.assertEqual(self.t.listed(), [("flour", 0, None)])
        next(iter(self.t.shopping.values()))["checked"] = True
        app.put_away({"items": app.bought(app.config())})
        self.assertEqual((len(self.t.entries), self.t.entries[eid]["amount"]), (1, 1.0))


if __name__ == "__main__":
    unittest.main()
