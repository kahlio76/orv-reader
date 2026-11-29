"""Builds data/entities.json: names of constellations, nebulae, items and places,
pulled from the epub text itself. Run with --review to print names first seen at or before ch. LIMIT."""
import json, re, sys, collections
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
ch = [json.loads((ROOT / "data" / "ch" / f"{i:04d}.json").read_text(encoding="utf-8")) for i in range(551)]
Q = r"['‘]([A-Z][^\]\n]*?)['’](?=[\s.,!?;:\]\)])"
PATTERNS = {
    "nebula": [r"\b[Nn]ebula,? " + Q],
    "constellation": [r"\b[Cc]onstellation,? " + Q, r"\b[Cc]onstellations,? " + Q],
    "item": [r"\b[Ii]tem,? " + Q,
             r"\b(?:sword|spear|blade|dagger|bow|armor|cloak|ring|staff|shield|weapon|necklace|bracelet)\b,? " + Q],
}
PLACE_SUFFIX = r"(?:Dome|Land|Island|Station|Dungeon|Complex|City|Mountain|Kingdom|Realm|Palace|Tower|Underworld|Archipelago|Temple|Castle)"
PLACE = re.compile(r"\b((?:[A-Z][\w'’-]+ ){0,3}" + PLACE_SUFFIX + r")\b")
STOP = {"Dome", "Land", "Island", "Station", "Dungeon", "Complex", "City", "Mountain", "Kingdom", "Realm", "Palace", "Tower",
        "Temple", "Castle", "The Dome", "The Land", "The City", "The Tower", "The Dungeon", "The Island", "The Station"}

found = {}   # (cat, name) -> {"first": n, "count": 0}
EXCLUDE = {"Kim Dokja", "Industrial Complex", "Demon Realm", "Dongui Bogam – Various Diseases (Upper Half of the Body)", "King Lycomedes"}
SEEDS = {
    "place": ["Gwanghwamun", "Nodeulseom", "Chungmuro", "Japan Dome", "Mount Olympus", "Context of the Constellations", "Edge of Darkness"],
    "item": ["Blade of Faith", "Soul Killing Spear"],
}
def add(cat, name, n):
    name = name.strip().rstrip("'’").strip()
    if len(name) < 4 or len(name) > 60: return
    if name in EXCLUDE or re.match(r"(The|Your|A) ", name): return
    if re.search(r"['’](?!s\b)[a-z]", name): return
    k = (cat, name)
    found.setdefault(k, {"first": n, "count": 0})

for c in ch:
    for p in c["p"]:
        for cat, pats in PATTERNS.items():
            for pat in pats:
                for m in re.finditer(pat, p):
                    add(cat, m.group(1), c["n"])
        for m in PLACE.finditer(p):
            nm = m.group(1).strip()
            if nm not in STOP: add("place", nm, c["n"])

for cat, names in SEEDS.items():
    for nm in names:
        first = next((c["n"] for c in ch for p in c["p"] if nm in p), None)
        if first: found.setdefault((cat, nm), {"first": first, "count": 0})

# count occurrences of each name across the book, and drop weak candidates
blob = [(c["n"], p) for c in ch for p in c["p"]]
for (cat, name), d in list(found.items()):
    pat = re.compile(r"(?<![\w])" + re.escape(name) + r"(?![\w])")
    d["count"] = sum(len(pat.findall(p)) for _, p in blob)
    minc = 3 if cat == "place" else 1
    if d["count"] < minc: del found[(cat, name)]

# one category per name: nebula > constellation > item > place
rank = {"nebula": 0, "constellation": 1, "item": 2, "place": 3}
best = {}
for (cat, name), d in found.items():
    if name not in best or rank[cat] < rank[best[name][0]]: best[name] = (cat, d)
out = [{"name": n, "cat": c, "first": d["first"], "count": d["count"]} for n, (c, d) in best.items()]
out.sort(key=lambda e: (e["cat"], e["first"], e["name"]))

if "--review" in sys.argv:
    limit = int(sys.argv[sys.argv.index("--review") + 1])
    for cat in ("constellation", "nebula", "item", "place"):
        early = [e for e in out if e["cat"] == cat and e["first"] <= limit]
        late = [e for e in out if e["cat"] == cat and e["first"] > limit]
        print(f"\n## {cat}: {len(early)} up to ch.{limit}, plus {len(late)} first seen later (not shown)")
        print("; ".join(f"{e['name']} ({e['count']})" for e in early))
else:
    (ROOT / "data" / "entities.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(len(out), "entities written", dict(collections.Counter(e["cat"] for e in out)))
