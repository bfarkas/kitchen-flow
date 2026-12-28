"""The Plan screen against an in-memory Tandoor: preview equals the planner, swap, hand entries, save, marks."""
import datetime as dt, json, os, unittest
from unittest import mock

import planner, week

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "planner.example.json")) as f:
    CFG = json.load(f)
START = dt.date(2027, 3, 1)


class Fake:
    def __init__(self):
        foods = ["salmon", "chicken", "pork", "eggs", "tofu"]
        self.recipes = {i: {"id": i, "name": f"{foods[i % 5]} {i}", "servings": 2, "working_time": 20, "waiting_time": 0, "keywords": [],
                            "steps": [{"ingredients": [{"food": {"name": foods[i % 5]}, "amount": 200, "unit": {"name": "g"}, "note": ""}]}]} for i in range(40)}
        self.plan, self.next = {}, 0

    def api(self, method, path, body=None):
        parts = path.strip("/").split("/")[1:]
        if parts[0] == "recipe":
            r = self.recipes[int(parts[1])]
            if method == "PATCH":
                r["keywords"] = body["keywords"]
            return r
        if parts[0] == "meal-type":
            return {"name": body["name"]}
        if method == "DELETE":
            return self.plan.pop(int(parts[1])) and None
        if method == "GET":
            return dict(self.plan[int(parts[1])])
        if method == "PATCH":
            self.plan[int(parts[1])].update(body)
            return self.plan[int(parts[1])]
        self.next += 1
        self.plan[self.next] = {"id": self.next, **body}
        return self.plan[self.next]

    def pages(self, path):
        if "meal-plan" in path:
            return list(self.plan.values())
        if "meal-type" in path:
            return [{"name": "Dinner"}, {"name": "Lunch"}]
        return list(self.recipes.values()) if "recipe" in path else []


class Week(unittest.TestCase):
    def setUp(self):
        self.t = Fake()
        week.DRAFT.clear()
        p = mock.patch.multiple(planner, api=self.t.api, pages=self.t.pages)
        p.start()
        self.addCleanup(p.stop)

    def ask(self, **more):
        return {"start": START.isoformat(), **more}

    def by_hand(self, day, recipe=None, title=""):
        self.t.api("POST", "/api/meal-plan/", {"recipe": recipe and self.t.recipes[recipe], "title": title, "note": "", "servings": 2,
                                                "from_date": f"{START + dt.timedelta(days=day)}T18:30:00+01:00", "meal_type": {"name": "Dinner"}})

    def plan(self):
        return week.plan(CFG, self.ask(meals={"dinner": planner.DAYS, "lunch": []}))

    def names(self, shown):
        return {(m["date"], m["meal"]): m["name"] for m in shown["plan"]}

    def test_preview_writes_nothing_is_repeatable_and_keeps_hand_meals(self):
        self.by_hand(0, recipe=1)
        self.by_hand(1, title="At grandma's")
        first = self.plan()
        self.assertEqual(len(self.t.plan), 2)
        self.assertEqual(first, self.plan())
        self.assertEqual([m["hand"] for m in first["plan"]], [True, True] + [False] * 5)
        cli = planner.propose(CFG, planner.week(CFG, START), [])["result"]
        self.assertEqual([m["name"] for m in first["plan"][2:]], [r["name"] for _, _, r, _, _ in cli])
        week.save(CFG, self.ask())
        self.assertEqual(len(self.t.plan), 7)
        self.assertEqual(self.names(week.shown(CFG, START)), self.names(first))

    def test_swap_changes_one_meal_in_the_preview_and_in_a_saved_week(self):
        before = self.names(self.plan())
        day = (START + dt.timedelta(days=2)).isoformat()
        offered = [before[(day, "dinner")]]
        for _ in range(3):
            after = self.names(week.swap(CFG, self.ask(date=day, meal="dinner")))
            self.assertEqual([k for k in before if before[k] != after[k]], [(day, "dinner")])
            offered.append(after[(day, "dinner")])
        self.assertEqual(len(set(offered)), 4)
        week.save(CFG, self.ask())
        saved = {e["id"]: e["recipe"]["name"] for e in self.t.plan.values()}
        week.swap(CFG, self.ask(date=day, meal="dinner"))
        self.assertEqual(saved, {e["id"]: e["recipe"]["name"] for e in self.t.plan.values()})  # not written yet
        week.save(CFG, self.ask())
        now = {e["id"]: e["recipe"]["name"] for e in self.t.plan.values()}
        self.assertEqual((len(now), len(set(saved.items()) - set(now.items()))), (7, 1))

    def test_save_refuses_when_tandoor_changed_meanwhile(self):
        self.plan()
        self.by_hand(3, recipe=1)
        with self.assertRaises(week.Refused):
            week.save(CFG, self.ask())
        self.assertEqual(len(self.t.plan), 1)

    def test_a_meal_shows_the_recipes_picture(self):
        for r in self.t.recipes.values():
            r["image"] = f"http://127.0.0.1:8100/media/recipes/ab-12_{r['id']}.jpeg"
        self.assertTrue(all(m["picture"].startswith("/media/recipes/ab-12_") for m in self.plan()["plan"]))
        for bad in (None, "", "http://x/media/recipes/../../api/food/", "http://x/api/recipe/1/"):
            self.assertIsNone(planner.picture(bad))

    def test_marks_are_keywords_and_keep_the_others(self):
        self.t.recipes[1]["keywords"] = [{"name": "Kids favorite"}]
        for which, words in (("yes", ["would cook"]), ("no", ["would not cook"]), (None, [])):
            week.mark(CFG, self.ask(recipe=1, mark=which))
            self.assertEqual([k["name"] for k in self.t.recipes[1]["keywords"]], ["Kids favorite"] + words)


class Grid(Week):
    """The week as a grid: move, add, note, remove, undo and three suggestions."""
    def cell(self, shown):
        return {e["id"]: (e["date"], e["meal"], e["name"], e["note"]) for e in shown["entries"]}

    def day(self, n):
        return (START + dt.timedelta(days=n)).isoformat()

    def test_text_and_recipes_are_added_moved_noted_removed_and_each_can_be_undone(self):
        added = week.add(CFG, self.ask(date=self.day(0), meal="breakfast", title="Leftovers?"))
        self.assertEqual(list(self.cell(added).values()), [(self.day(0), "breakfast", "Leftovers?", "")])
        meal = week.add(CFG, self.ask(date=self.day(1), meal="dinner", recipe=1, note="no onions"))
        one = max(self.cell(meal))
        self.assertEqual(self.cell(meal)[one], (self.day(1), "dinner", "chicken 1", "no onions"))
        self.assertIn("To buy: chicken", self.t.plan[one]["note"])
        moved = week.move(CFG, self.ask(id=one, date=self.day(3), meal="lunch"))
        self.assertEqual(self.cell(moved)[one], (self.day(3), "lunch", "chicken 1", "no onions"))
        back = week.undo(CFG, self.ask(undo=moved["undo"]))
        self.assertEqual(self.cell(back)[one], (self.day(1), "dinner", "chicken 1", "no onions"))
        noted = week.change(CFG, self.ask(id=one, note="[planner] Side: rice 9 g"))
        self.assertEqual(self.cell(noted)[one][3], "Side: rice 9 g")
        self.assertEqual(planner.side_of(self.t.plan[one]["note"]), {"potato": 400})  # the user's words do not steer the planner
        gone = week.remove(CFG, self.ask(id=one))
        self.assertNotIn(one, self.cell(gone))
        self.assertIn("chicken 1", [v[2] for v in self.cell(week.undo(CFG, self.ask(undo=gone["undo"]))).values()])
        with self.assertRaises(week.Refused):
            week.undo(CFG, self.ask(undo=gone["undo"]))
        with self.assertRaises(week.Refused):
            week.add(CFG, self.ask(date=self.day(0), meal="dinner", title=" "))

    def test_a_planner_meal_that_was_moved_stays_when_the_week_is_planned_again(self):
        self.plan()
        week.save(CFG, self.ask())
        first = min(self.t.plan)
        name = self.t.plan[first]["recipe"]["name"]
        week.move(CFG, self.ask(id=first, date=self.day(0), meal="lunch"))
        again = self.plan()
        self.assertEqual([m["name"] for m in again["plan"] if m["meal"] == "lunch"], [name])
        self.assertTrue(next(m for m in again["plan"] if m["meal"] == "lunch")["uses"] == [])
        week.save(CFG, self.ask())
        self.assertIn(first, self.t.plan)

    def test_reading_ahead_renews_recipes_before_a_tap_has_to(self):
        with mock.patch.object(planner, "CACHE", {}), mock.patch.object(planner.time, "monotonic") as clock:
            for r in self.t.recipes.values():
                r["updated_at"] = "2027-02-01"
            clock.return_value = 0
            planner.all_recipes()
            clock.return_value = 4000
            with mock.patch.object(planner, "load_recipe", side_effect=planner.load_recipe) as load:
                planner.all_recipes()
                self.assertEqual(load.call_count, 0)
                planner.all_recipes(3600)
                self.assertEqual(load.call_count, len(self.t.recipes))

    def test_three_suggestions_with_the_fewest_purchases_and_others_on_request(self):
        stock = [{"food": {"name": "tofu"}, "amount": "900", "unit": {"name": "g"}, "expires": "2099-01-01", "note": "",
                  "created_at": "2026-12-01T10:00:00", "inventory_location": {"is_freezer": False}}]
        self.t.recipes[5]["steps"][0]["ingredients"].append({"food": {"name": "leek"}, "amount": 1, "unit": None, "note": ""})
        with mock.patch.object(week, "inventory", lambda: stock):
            first = week.suggest(CFG, START, START, "dinner", 0)
            self.assertEqual(len(first["ideas"]), 3)
            self.assertTrue(all(i["name"].startswith("tofu") and i["buy"] == [] for i in first["ideas"]), first)
            other = week.suggest(CFG, START, START, "dinner", 1)
            self.assertFalse({i["recipe"] for i in first["ideas"]} & {i["recipe"] for i in other["ideas"]})
            self.assertEqual(week.suggest(CFG, START, START, "breakfast", 0)["ideas"], [])


if __name__ == "__main__":
    unittest.main()
