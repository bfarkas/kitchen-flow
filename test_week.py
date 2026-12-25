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
        if method == "DELETE":
            return self.plan.pop(int(parts[1])) and None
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


if __name__ == "__main__":
    unittest.main()
