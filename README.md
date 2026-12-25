# kitchen-flow
Kitchen stock and meal planning web app on top of [Tandoor Recipes](https://docs.tandoor.dev/).

A page for the phone and tablet home screen: stock by fridge, freezer and pantry, one tap for
"used up", "half left" and "move", and undo for every change. Stock lives in Tandoor only. The app
keeps a small undo journal in `data/`. It has no login, so it must only be reachable from your home
network and VPN.

`planner.py` plans a week of meals from the same stock (`python3 planner.py --help`).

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

    python3 test_app.py
    cp planner.example.json planner.json && python3 planner.py --selftest   # only on a fresh checkout

## How stock is stored

* Used up sets the amount to 0; the entry and Tandoor's history stay.
* A "have, low, out" item is a normal entry with the note `basic` (the unit means nothing) and the amount 1, 0.25 or 0.
* An entry without a best-before date gets an estimate from `shelf_days` in `planner.json`.
* Food past its date is left out of meal plans until someone taps "Still good".
