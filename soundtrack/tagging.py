"""Track tagging (docs/tagging-pipeline.md).

Mood tags come only from sound ("heard") and real listener data ("crowd"). The title, artist and
album are used only to look a song up and to find its soundtrack function, never to set its mood.
`combine` does not even receive them.
"""
import datetime as dt
import json
import subprocess
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

from . import store
from .matcher import load_config

HERE = Path(__file__).resolve().parent
LEX = json.loads((HERE / "config" / "tag_lexicon.json").read_text(encoding="utf-8"))
TRUST = ["user", "heard", "crowd", "guessed"]
OST_WORDS = ("soundtrack", "original score", " ost", "o.s.t", "video game", "anime", "game music", "bgm")


# ---------- Last.fm crowd tags ----------

def lastfm_enabled():
    """Last.fm is used for mood only if switched on in config/tag_lexicon.json and a key is saved."""
    return bool(LEX.get("use_for_mood", True) and lastfm_key())


def lastfm_key():
    return store.read("lastfm.json", {}).get("api_key")


def lastfm_top_tags(artist, track, key=None):
    key = key or lastfm_key()
    if not key:
        raise RuntimeError("no Last.fm API key. Run: python3 -m soundtrack.cli lastfm-setup <key>")
    q = urllib.parse.urlencode({"method": "track.gettoptags", "artist": artist, "track": track,
                                "api_key": key, "format": "json", "autocorrect": 1})
    req = urllib.request.Request("https://ws.audioscrobbler.com/2.0/?" + q, headers={"User-Agent": "reader-soundtrack/1.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.loads(r.read())
    tags = (data.get("toptags") or {}).get("tag") or []
    return [{"name": t["name"].lower().strip(), "count": int(t.get("count", 0))} for t in tags]


def axes_from_lastfm(tags):
    """Count-weighted average of lexicon targets per axis, pulled toward 5. None if too thin."""
    cfg = load_config()
    lex, prior = LEX["tags"], LEX["prior_weight"]
    sums = {a: 5.0 * prior for a in cfg["axes"]}
    weights = {a: float(prior) for a in cfg["axes"]}
    matched = 0
    for t in tags:
        tgt = lex.get(t["name"])
        if not tgt or t["count"] <= 0:
            continue
        matched += t["count"]
        for a, v in tgt.items():
            sums[a] += v * t["count"]
            weights[a] += t["count"]
    if matched < LEX["min_matched_weight"]:
        return None
    names = {t["name"] for t in tags if t["count"] >= 10}
    fn = None
    for f, words in LEX["function_hints"].items():
        if names & set(words):
            fn = f
    out = {"axes": {a: round(sums[a] / weights[a], 2) for a in cfg["axes"]}, "matched_weight": matched,
           "tags": [t["name"] for t in tags[:12]]}
    if fn:
        out["function_hint"] = fn
    if names & set(LEX["instrumental_tags"]):
        out["has_vocals"] = False
    return out


# ---------- combining evidence ----------

def combine(track, evidence):
    """evidence: {"heard": {axes...}, "crowd": {axes...}, "guessed": {axes...}} (any subset).
    The highest-trust source sets the axes; user corrections live in user_axes and win in the matcher.
    No evidence means no axes, whatever the song is called."""
    cfg = load_config()
    out = {k: v for k, v in track.items() if k not in ("axes", "confidence")}
    srcs = []
    for level in ("heard", "crowd", "guessed"):
        ev = evidence.get(level)
        if ev and all(a in ev for a in cfg["axes"]):
            out["axes"] = {a: float(ev[a]) for a in cfg["axes"]}
            out["confidence"] = level
            break
    for level, names in (("heard", ["clap"]), ("crowd", ["lastfm"]), ("guessed", ["llm_guess"])):
        if evidence.get(level):
            srcs += names
    if track.get("function_source") == "ost_search":
        srcs.append("ost_search")
    if track.get("user_axes"):
        srcs.insert(0, "user")
    if srcs:
        out["sources"] = list(dict.fromkeys(srcs))
    return out


def retag(track):
    ev = track.get("evidence") or {}
    evidence = {}
    if ev.get("heard"):
        evidence["heard"] = ev["heard"]["axes"]
    if LEX.get("use_for_mood", True) and ev.get("lastfm") and ev["lastfm"].get("axes"):
        evidence["crowd"] = ev["lastfm"]["axes"]
    if ev.get("guess"):
        evidence["guessed"] = ev["guess"]["axes"]
    return combine(track, evidence)


# ---------- soundtrack function (web search) ----------

def looks_like_ost(track):
    blob = " ".join([track.get("album", ""), " ".join(track.get("styles") or [])]).lower()
    return any(w in blob for w in OST_WORDS)


def ost_function_batch(batch, model="haiku"):
    """Ask Claude, with web search only, where each soundtrack piece is used. Titles are fine here:
    this sets function (battle/story/other), not mood."""
    lines = "\n".join(f'{i}. "{t["name"]}" by {", ".join(t["artists"])} (album: {t.get("album","")})' for i, t in enumerate(batch))
    prompt = (
        "For each soundtrack piece below, search the web to find where it is used in its game, anime or film.\n"
        "function: \"battle\" if it plays during fights or boss battles; \"story\" if it is an ending theme, a character "
        "theme, or cutscene music tied to a specific story moment; otherwise \"other\".\n"
        "source_work: the game/anime/film it comes from.\n"
        f"{lines}\n\n"
        "Reply with only JSON: {\"items\": [{\"i\": 0, \"function\": \"battle\", \"source_work\": \"...\"}]}"
    )
    with tempfile.TemporaryDirectory() as td:
        r = subprocess.run(["claude", "-p", "--model", model, "--tools", "WebSearch", "--allowedTools", "WebSearch",
                            "--no-session-persistence"], input=prompt, capture_output=True, text=True, cwd=td, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[:300])
    from .scenes import parse_json
    out = {}
    for it in parse_json(r.stdout).get("items", []):
        try:
            t = batch[int(it["i"])]
        except (KeyError, ValueError, IndexError):
            continue
        if it.get("function") in ("battle", "story", "other"):
            out[t["spotify_id"]] = {"function": it["function"], "source_work": str(it.get("source_work") or "")[:80]}
    return out


# ---------- run order steps ----------

def sync_library():
    from . import spotify
    saved = spotify.saved_tracks()
    genres = spotify.artist_genres([a for t in saved for a in t.get("artist_ids", [])])
    with store.lock:
        tracks = store.load_tracks()
        seen = set()
        for s in saved:
            cur = tracks.get(s["spotify_id"], {})
            cur.update(s)
            cur["in_library"] = True
            cur["styles"] = sorted({g for a in s.get("artist_ids", []) for g in genres.get(a, [])})
            tracks[s["spotify_id"]] = cur
            seen.add(s["spotify_id"])
        for tid, t in tracks.items():
            if tid not in seen and t.get("in_library"):
                t["in_library"] = False
        store.save_tracks(tracks)
    return len(saved)


def sync_recent(days=30):
    """Spotify only returns the last 50 plays, so every sync adds to a local play log."""
    from . import spotify
    plays = store.read("plays.json", {})
    new = spotify.recently_played()
    for p in new:
        plays[p["played_at"]] = p["spotify_id"]
    cutoff = (dt.datetime.utcnow() - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    plays = {k: v for k, v in plays.items() if k >= cutoff}
    store.write("plays.json", plays)
    counts = {}
    for tid in plays.values():
        counts[tid] = counts.get(tid, 0) + 1
    with store.lock:
        tracks = store.load_tracks()
        for p in new:
            if p["spotify_id"] not in tracks:
                tracks[p["spotify_id"]] = dict(p, in_library=False)
                tracks[p["spotify_id"]].pop("played_at", None)
        for tid, t in tracks.items():
            t["recent_play_count"] = counts.get(tid, 0)
        store.save_tracks(tracks)
    return len(new)


def tag_lastfm(limit=None, refresh=False):
    key = lastfm_key()
    tracks = store.load_tracks()
    todo = [t for t in tracks.values() if refresh or "lastfm" not in (t.get("evidence") or {})]
    if limit:
        todo = todo[:limit]
    done, pending = 0, {}

    def flush():
        # merge into a fresh read so changes made meanwhile (feedback, other tracks) are kept
        with store.lock:
            all_t = store.load_tracks()
            for tid, res in pending.items():
                cur = all_t.get(tid)
                if cur is None:
                    continue
                cur.setdefault("evidence", {})["lastfm"] = res
                if res.get("function_hint") and not cur.get("function"):
                    cur["function"] = res["function_hint"]
                if "has_vocals" in res:
                    cur["has_vocals"] = res["has_vocals"]
                all_t[tid] = retag(cur)
            store.save_tracks(all_t)
        pending.clear()

    import time
    for t in todo:
        tags = None
        for attempt in range(3):            # Last.fm allows about 5 requests a second
            try:
                time.sleep(0.25 * (attempt + 1))
                tags = lastfm_top_tags(t["artists"][0], t["name"], key) if t.get("artists") else []
                break
            except Exception:
                time.sleep(2)
        if tags is None:
            continue
        pending[t["spotify_id"]] = axes_from_lastfm(tags) or {"axes": None, "tags": [x["name"] for x in tags[:12]]}
        done += 1
        if len(pending) >= 25:
            flush()
    if pending:
        flush()
    return done


def tag_ost(batch_size=15):
    tracks = store.load_tracks()
    todo = [t for t in tracks.values() if looks_like_ost(t) and t.get("function_source") != "ost_search"]
    done = 0
    for i in range(0, len(todo), batch_size):
        try:
            res = ost_function_batch(todo[i:i + batch_size])
        except Exception:
            continue
        with store.lock:
            all_t = store.load_tracks()
            for tid, r in res.items():
                all_t[tid].update(r, function_source="ost_search")
                all_t[tid] = retag(all_t[tid])
                done += 1
            store.save_tracks(all_t)
    return done


def audio_queue():
    """Priority order for overnight capture: no evidence, then sources that disagree, then the rest."""
    cfg = load_config()
    tracks = store.load_tracks()
    none_, disagree, rest = [], [], []
    for t in tracks.values():
        ev = t.get("evidence") or {}
        if ev.get("heard"):
            continue
        crowd = (ev.get("lastfm") or {}).get("axes") if LEX.get("use_for_mood", True) else None
        guess = (ev.get("guess") or {}).get("axes")
        if not crowd and not guess:
            none_.append(t["spotify_id"])
        elif crowd and guess and max(abs(crowd[a] - guess[a]) for a in cfg["axes"]) >= 3:
            disagree.append(t["spotify_id"])
        else:
            rest.append(t["spotify_id"])
    q = none_ + disagree + rest
    store.write("audio_queue.json", q)
    return q


def add_outside(candidates):
    """Look up LLM-proposed outside songs on Spotify and tag them through the same pipeline.
    Without Last.fm data they stay 'guessed', which can never beat a song with real evidence."""
    from . import spotify
    key = lastfm_key()
    added = []
    for c in candidates:
        try:
            hit = spotify.search_track(c["name"], c["artist"])
        except Exception:
            continue
        if not hit:
            continue
        with store.lock:
            tracks = store.load_tracks()
            cur = tracks.get(hit["spotify_id"], dict(hit, in_library=False))
            ev = cur.setdefault("evidence", {})
            if c.get("axes"):
                ev["guess"] = {"axes": c["axes"]}
            if key and LEX.get("use_for_mood", True) and "lastfm" not in ev:
                try:
                    ev["lastfm"] = axes_from_lastfm(lastfm_top_tags(hit["artists"][0], hit["name"], key)) or {"axes": None}
                except Exception:
                    pass
            cur["outside"] = True
            tracks[hit["spotify_id"]] = retag(cur)
            store.save_tracks(tracks)
        added.append(hit["spotify_id"])
    return added
