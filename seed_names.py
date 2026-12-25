"""Stores a German and English name for every Tandoor food, once.

    git clone --depth 1 https://github.com/TandoorRecipes/open-tandoor-data /tmp/od
    docker compose run --rm -T -v /tmp/od/build:/od:ro kitchen python3 seed_names.py /od

Sources: food_names.json first, then Open Tandoor Data for foods imported from it. Names already stored stay.
"""
import json, sys

import names, planner

with open(sys.argv[1] + "/de.json", encoding="utf-8") as f:
    open_de = json.load(f)["food"]
db, added, missing = names.connect(), 0, []
for food in planner.pages("/api/food/"):
    de, en = names.pair({"name": food["name"]})
    de = de or open_de.get(food.get("open_data_slug"), {}).get("name")
    if de:
        added += db.execute("INSERT OR IGNORE INTO names VALUES (?,?,?)", (food["id"], de, en)).rowcount
    else:
        missing.append(food["name"])
db.commit()
print(f"{added} foods named; without a German name: {', '.join(missing) or 'none'}")
