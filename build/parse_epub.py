import sys, json, re
from html.parser import HTMLParser
from pathlib import Path
import xml.etree.ElementTree as ET

src = Path(sys.argv[1])          # unpacked epub OEBPS dir
out = Path(sys.argv[2])          # output json

ns = {"o": "http://www.idpf.org/2007/opf"}
opf = ET.parse(src / "content.opf").getroot()
manifest = {i.get("id"): i.get("href") for i in opf.find("o:manifest", ns)}
spine = [i.get("idref") for i in opf.find("o:spine", ns)]

class P(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""; self.paras = []; self._tag = None; self._buf = []
    def handle_starttag(self, tag, a):
        if tag in ("h1","h2","h3","p"):
            self._tag = tag; self._buf = []
    def handle_endtag(self, tag):
        if tag == self._tag:
            t = re.sub(r"\s+", " ", "".join(self._buf)).strip()
            if t:
                if tag == "p": self.paras.append(t)
                elif not self.title: self.title = t
            self._tag = None
    def handle_data(self, d):
        if self._tag: self._buf.append(d)

chapters = []
for idref in spine:
    href = manifest.get(idref, "")
    if not href.startswith("chap_"): continue
    p = P(); p.feed((src / href).read_text(encoding="utf-8"))
    m = re.match(r"Chapter\s+(\d+):\s*(.*)", p.title)
    num = int(m.group(1)) if m else None
    rest = m.group(2) if m else p.title
    ep = re.match(r"(Ep\.\s*\d+|Epilogue|Prologue)[^\w]*(.*)", rest)
    chapters.append({
        "i": len(chapters), "n": num, "title": rest,
        "ep": ep.group(1) if ep else "", "p": p.paras,
    })

out.write_text(json.dumps(chapters, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
words = sum(len(x.split()) for c in chapters for x in c["p"])
print(f"{len(chapters)} chapters, {words:,} words, {out.stat().st_size/1e6:.1f} MB")
print("first:", chapters[0]["n"], chapters[0]["title"])
print("last:", chapters[-1]["n"], chapters[-1]["title"])
