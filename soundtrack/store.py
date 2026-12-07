"""Files under state/soundtrack/. Tags and numbers only; no audio is ever written here."""
import json
import os
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "state" / "soundtrack"
lock = threading.RLock()


def set_root(path):
    """Tests point the store at a temp folder."""
    global ROOT
    ROOT = Path(path)


def _p(*parts):
    p = ROOT.joinpath(*parts)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def read(name, default):
    try:
        return json.loads(_p(name).read_text(encoding="utf-8"))
    except Exception:
        return default


def write(name, obj):
    with lock:
        p = _p(name)
        # unique per process and thread: the reader server and the CLI can write at the same time
        tmp = p.with_suffix(f"{p.suffix}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, p)


def append_log(name, obj):
    with lock:
        with _p(name).open("a", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")


# ---------- tracks ----------

def load_tracks():
    return read("tracks.json", {})


def save_tracks(tracks):
    write("tracks.json", tracks)


def update_track(spotify_id, **fields):
    with lock:
        t = load_tracks()
        cur = t.setdefault(spotify_id, {"spotify_id": spotify_id})
        cur.update(fields)
        save_tracks(t)
        return cur


# ---------- cues ----------

def load_cues(book_id, ch):
    p = ROOT / "cues" / book_id / f"{ch:04d}.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def save_cues(book_id, ch, cues):
    write(f"cues/{book_id}/{ch:04d}.json", cues)


def all_cues(book_id):
    d = ROOT / "cues" / book_id
    out = []
    if d.exists():
        for f in sorted(d.glob("*.json")):
            out += json.loads(f.read_text(encoding="utf-8"))
    return out


def cached_chapters(book_id):
    d = ROOT / "cues" / book_id
    return sorted(int(f.stem) for f in d.glob("*.json")) if d.exists() else []


# ---------- feedback state ----------

def pins():
    return read("pins.json", {})


def skips():
    return read("skips.json", {"by_cue": {}, "by_track": {}})


def settings(defaults):
    s = dict(defaults)
    s.update(read("settings.json", {}))
    return s
