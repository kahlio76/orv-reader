import json, re, sys
from pathlib import Path
data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
out = Path(sys.argv[2]); (out / "ch").mkdir(parents=True, exist_ok=True)
index = []
for c in data:
    (out / "ch" / f"{c['i']:04d}.json").write_text(json.dumps(c, ensure_ascii=False, separators=(",",":")), encoding="utf-8")
    index.append({"i": c["i"], "n": c["n"], "t": c["title"], "w": sum(len(x.split()) for x in c["p"])})
(out / "index.json").write_text(json.dumps(index, ensure_ascii=False, separators=(",",":")), encoding="utf-8")
print("wrote", len(index), "chapter files")
def first(word):
    for c in data:
        if any(re.search(word, x, re.I) for x in c["p"]):
            return c["n"], c["title"]
for w in ["Kaizenix", "Michael", "Wukong|Golden Headband"]:
    print(w, "->", first(w))
