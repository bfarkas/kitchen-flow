# kitchen-flow
Kitchen stock and meal planning web app on top of [Tandoor Recipes](https://docs.tandoor.dev/).

A page for the phone and tablet home screen: stock by fridge, freezer and pantry, one tap for
"used up", "half left" and "move", and undo for every change. Stock lives in Tandoor only. The app
keeps a small undo journal in `data/`. It has no login, so it must only be reachable from your home
network and VPN.

"Plan" shows the week as a grid: days across, breakfast, lunch and dinner down. Drag a meal to another cell (on a
phone, hold it first), add any text such as "leftovers?", put a note on a meal, or ask for three dishes that fit a
cell: cooked from what is at home, with as little to buy as possible. Every change goes to Tandoor's meal plan at
once and can be undone. A planner meal you move or edit is kept when the week is planned again.

"Plan automatically" plans a week of meals from the same stock: pick the days, look at the preview with what each meal
uses and what to buy, swap single meals, then save it to Tandoor's meal plan. Meals entered by hand stay.
"Would cook" and "Would not" set those keywords on the recipe. Recipes tagged "special occasion" are never
suggested; plan them by hand. A side dish is added only to meat or fish without potatoes, rice or the like
(`side_dishes` in `planner.json`), never to a full meal such as pasta, a curry or a stew. The planning itself is `planner.py`, which
also works on the command line (`python3 planner.py --help`).

## Cooked meals

Today's planned meals show at the top with a "Cooked" button. It lists what the meal takes from stock (sides and
stand-ins included), lets you change the amounts, books them in Tandoor's stock, writes Tandoor's cook log and
starts the meal plan note with `[cooked]`, so the planner does not take the food a second time. Undo is in the card
and under "Recent changes". Amounts never go below zero, and basics are not touched.

Marking a meal as cooked in Tandoor's own page does not reduce stock. Only the button does.

Saving a week writes what it needs beyond the stock to Tandoor's shopping list, plus basics that are low or
out. The app only changes entries it wrote; entries added by hand stay. Tick items in Tandoor or kitshn,
then "Put away" books them into stock with place and date filled in.

## SoLaWi delivery

Under "Add food", "Paste a SoLaWi delivery": paste the message, check each item, save. No AI. Names are matched in
German and English, unknown ones wait for a decision, amounts the message does not name are marked as guesses, and
one undo removes the whole delivery. The entries get a note starting with "SoLaWi", which the planner prefers.

## Run

    cp .env.example .env              # add the Tandoor token and your host name, then: chmod 600 .env
    cp planner.example.json planner.json   # your household settings, not committed
    mkdir -p data
    docker compose up -d --build

The app listens on `127.0.0.1:8110`. Put a reverse proxy with HTTPS in front of it
(`deploy/Caddyfile.example`) and point the host name at your server in your local DNS.
On the iPhone or iPad, open the address in Safari and choose Share, "Add to Home Screen".

Tandoor needs a storage location marked as freezer, one with "fridge" or "Kühlschrank" in its
name, and any other one as pantry.

## Update

    git pull && docker compose up -d --build

## Test

    python3 test_app.py && python3 test_week.py && python3 test_shop.py
    cp planner.example.json planner.json && python3 planner.py --selftest   # only on a fresh checkout

## Food names

Tandoor has one name per food. The app keeps a German and an English name per food ID in `data/`, and
foods with the same English name count as one, so "Wirsing" matches "savoy cabbage". Fill the names once:

    git clone --depth 1 https://github.com/TandoorRecipes/open-tandoor-data /tmp/od
    docker compose run --rm -T -v /tmp/od/build:/od:ro kitchen python3 seed_names.py /od

`food_names.json` (English to German) covers foods without a stored name. Names can be changed in the app.

## How stock is stored

* Used up sets the amount to 0; the entry and Tandoor's history stay.
* A "have, low, out" item is a normal entry with the note `basic` (the unit means nothing) and the amount 1, 0.25 or 0.
  The planner lists it under Shopping only when it is low or out. `staples` in `planner.json` are always at home;
  `pantry_starter_list` is only the tick list and counts for nothing until ticked.
* An entry without a best-before date gets an estimate from `shelf_days` in `planner.json`.
* Food past its date is left out of meal plans until someone taps "Still good".
