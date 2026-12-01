import re, sys, collections
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))
import server as s
READ_TO = 313
tok = re.compile(r"[A-Za-z']{6,}")
early = set(); late = collections.Counter()
early_text = []
for c in s.CHAPTERS:
    for p in c["p"]:
        ws = {w.lower() for w in tok.findall(p)}
        if c["i"] <= READ_TO: early |= ws; early_text.append(p.lower())
        else: late.update(ws)
blob = "\n".join(early_text)
sample = [w for w, n in late.items() if n >= 10 and w not in early][:40]
flagged = [w for w in sample if s.search(w, READ_TO)]
explained = [w for w in flagged if w in blob]            # term is a substring of earlier text
hit_after_gate = 0
for w in flagged:
    if any(h["i"] > READ_TO for h in s.search(w, READ_TO, limit=1000)): hit_after_gate += 1
print("flagged:", len(flagged), "| explained by substring in earlier text:", len(explained), "| hits beyond the gate:", hit_after_gate)
