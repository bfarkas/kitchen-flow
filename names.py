"""German and English names per Tandoor food. A food is matched by its ID, through its English name.

Names come from the app's own table (per food ID), otherwise from food_names.json (English -> German).
Two foods with the same English name count as the same food.
"""
import functools, json, os, sqlite3

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "food_names.json"), encoding="utf-8") as f:
    EN_DE = json.load(f)
DE_EN = {}
for en, de in EN_DE.items():
    DE_EN.setdefault(de.lower(), en)


def database():
    return os.environ.get("JOURNAL", os.path.join(HERE, "data", "journal.db"))


def connect():
    db = sqlite3.connect(database())
    db.execute("CREATE TABLE IF NOT EXISTS names (food INTEGER PRIMARY KEY, de TEXT, en TEXT)")
    return db


@functools.lru_cache(maxsize=1)
def _read(path, changed):
    db = connect()
    out = {food: (de, en) for food, de, en in db.execute("SELECT food, de, en FROM names")}
    db.close()
    return out


def stored():
    path = database()
    return _read(path, os.stat(path).st_mtime_ns) if os.path.exists(path) else {}


def canon(word):
    """The English name a German or English word stands for, lower case."""
    w = word.strip().lower()
    return w if w in EN_DE else DE_EN.get(w, w)


def pair(food):
    """(German, English) for a Tandoor food; German is None when nobody has named it yet."""
    own = stored().get(food.get("id"))
    if own:
        return own[0] or None, own[1] or food["name"]
    name = food["name"]
    if name.lower() in EN_DE:
        return EN_DE[name.lower()], name
    if name.lower() in DE_EN:
        return name, DE_EN[name.lower()]
    return None, name


def key(food):
    return canon(pair(food)[1])
