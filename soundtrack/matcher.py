"""Matcher: scores every tagged track against each scene cue and picks one (SPEC.md section 5).

Pure functions. No network, no files except the config. Every number comes from config/scoring.json.
"""
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / "config" / "scoring.json"


def load_config(path=None):
    return json.loads(Path(path or CONFIG_PATH).read_text(encoding="utf-8"))


def cue_key(cue):
    return f"{cue['book_id']}:{cue['chapter']}:{cue['anchor']}"


def cue_sort_key(cue):
    a = str(cue.get("anchor", ""))
    try:
        p = int(a.lstrip("p"))
    except ValueError:
        p = 0
    return (cue["chapter"], p)


# ---------- track helpers ----------

def effective_axes(track, cfg):
    """Tagged axes with user corrections applied on top. None if the track has no tags yet."""
    base = track.get("axes")
    user = track.get("user_axes") or {}
    if not base and not user:
        return None
    out = {}
    for a in cfg["axes"]:
        v = user.get(a, (base or {}).get(a))
        if v is None:
            return None
        out[a] = max(0.0, min(10.0, float(v)))
    return out


def effective_confidence(track):
    if track.get("user_axes"):
        return "user"
    return track.get("confidence")


def has_evidence(track, cfg):
    conf = effective_confidence(track)
    return conf in cfg["confidence"]["order"] and conf != "guessed"


def relates_to_book(track, book_id, cfg):
    src = (track.get("source_work") or "").lower()
    if not src:
        return False
    names = cfg.get("books", {}).get(book_id, {}).get("source_works", [book_id])
    return any(n.lower() in src or src in n.lower() for n in names)


def is_baggage(track, book_id, cfg):
    """Story tracks carry baggage. Battle themes are exempt unless skips taught us otherwise."""
    if relates_to_book(track, book_id, cfg):
        return False
    if track.get("function") == "story":
        return True
    return bool(track.get("baggage_learned"))


def is_out_of_world(track, book_id, cfg):
    styles = [s.lower() for s in track.get("styles") or []]
    bad = cfg.get("books", {}).get(book_id, {}).get("out_of_world_styles", [])
    return any(b in s for s in styles for b in bad)


def lyrics_contradiction(track, cue, cfg):
    theme = (track.get("lyric_theme") or "").lower()
    if not theme or track.get("has_vocals") is False:
        return False
    mood = (cue.get("now") or "").lower()
    for key, words in cfg.get("lyrics", {}).get("contradictions", {}).items():
        if key in theme and any(w in mood for w in words):
            return True
    return False


# ---------- scoring ----------

def base_score(scene_axes, track_axes, cfg):
    w = cfg["axis_weights"]
    extra = cfg.get("base", {}).get("resolved_overshoot_extra_weight", 0.0)
    num = den = 0.0
    for a in cfg["axes"]:
        s, t = float(scene_axes.get(a, 5)), float(track_axes[a])
        wa = w.get(a, 1.0)
        den += wa
        if a == "resolved" and t > s:
            wa += extra
        num += wa * (t - s) ** 2
    return max(0.0, 10.0 - math.sqrt(num / den))


def repeat_penalty(track_id, chapter, history, cfg):
    m = cfg["modifiers"]
    used = history.get(track_id)
    if used is None or used > chapter:
        return 0.0
    fade = max(1, m["repeat_penalty_fade_chapters"])
    left = max(0.0, 1.0 - (chapter - used) / fade)
    return m["repeat_penalty_start"] * left


def score(cue, track, ctx):
    """Score breakdown for one track at one cue. ctx = {cfg, settings, history}."""
    cfg, settings = ctx["cfg"], ctx.get("settings", {})
    m = cfg["modifiers"]
    axes = effective_axes(track, cfg)
    if axes is None:
        return None
    book = cue["book_id"]
    peak = bool(cue.get("peak"))
    b = {"base": round(base_score(cue["axes"], axes, cfg), 3)}
    b["library"] = (m["library_bonus_peak"] if peak else m["library_bonus"]) if track.get("in_library") else 0.0
    b["recent"] = m["recent_play_bonus"] if (not track.get("in_library") and
                                            (track.get("recent_play_count") or 0) >= cfg.get("recent_play_min", 1)) else 0.0
    bag = is_baggage(track, book, cfg)
    b["boss"] = m["boss_bump_brawl"] if (track.get("function") == "battle" and cue.get("combat") == "brawl" and not bag) else 0.0
    b["baggage"] = m["story_baggage"] if bag else 0.0
    commentary = settings.get("commentary_mode", cfg["settings_defaults"]["commentary_mode"])
    b["out_of_world"] = m["out_of_world"] if (not commentary and is_out_of_world(track, book, cfg)) else 0.0
    b["repeat"] = round(repeat_penalty(track["spotify_id"], cue["chapter"], ctx.get("history", {}), cfg), 3)
    b["lyrics"] = m.get("lyrics_contradiction", -3.0) if lyrics_contradiction(track, cue, cfg) else 0.0
    b["total"] = round(sum(v for k, v in b.items()), 3)
    return b


# ---------- reservations (section 5.6) ----------

def plan_reservations(cues, tracks, ctx):
    """Give each peak cue its best-fitting track, unique across peaks. Returns {cue_key: track_id}.

    Explicit cue.reserved_track (from the lookahead pass) wins. The rest is a greedy assignment over
    (score, peak, track) pairs, best score first, so the strongest fit gets its track.
    """
    cfg = ctx["cfg"]
    min_score = cfg["min_score"]
    k = cfg.get("reservation", {}).get("top_k_per_peak", 5)
    out, taken = {}, set()
    for c in cues:
        if c.get("peak") and c.get("reserved_track"):
            out[cue_key(c)] = c["reserved_track"]
            taken.add(c["reserved_track"])
    pairs = []
    plan_ctx = dict(ctx, history={})
    for c in cues:
        if not c.get("peak") or cue_key(c) in out or c.get("pinned_track"):
            continue
        scored = []
        for t in tracks:
            if not has_evidence(t, cfg):
                continue
            s = score(c, t, plan_ctx)
            if s and s["total"] >= min_score:
                scored.append((s["total"], t["spotify_id"]))
        scored.sort(reverse=True)
        pairs += [(sc, cue_key(c), tid) for sc, tid in scored[:k]]
    pairs.sort(reverse=True)
    for sc, ck, tid in pairs:
        if ck in out or tid in taken:
            continue
        out[ck] = tid
        taken.add(tid)
    return out


def held_back(cue, reservations, cue_by_key, cfg):
    """Tracks reserved for a later peak within the window are not available at this cue."""
    window = cfg.get("reservation", {}).get("window_chapters", 60)
    me = cue_sort_key(cue)
    held = set()
    for ck, tid in reservations.items():
        rc = cue_by_key.get(ck)
        if rc is None or ck == cue_key(cue):
            continue
        if cue_sort_key(rc) > me and rc["chapter"] - cue["chapter"] <= window:
            held.add(tid)
    return held


# ---------- picking ----------

def pick_for_cue(cue, tracks, ctx, exclude=(), reserved=None, pinned=None):
    """Returns {pick, via, score, breakdown, ranked}. pick is None when nothing clears min_score
    (keep the current track playing; a confident wrong card is worse than no card)."""
    cfg = ctx["cfg"]
    min_score = cfg["min_score"]
    by_id = {t["spotify_id"]: t for t in tracks}
    pinned = pinned or cue.get("pinned_track")
    if pinned:
        t = by_id.get(pinned)
        s = score(cue, t, ctx) if t else None
        return {"pick": pinned, "via": "pin", "score": s["total"] if s else None, "breakdown": s, "ranked": []}

    ranked = []
    for t in tracks:
        if t["spotify_id"] in exclude:
            continue
        s = score(cue, t, ctx)
        if s is None:
            continue
        ranked.append((s["total"], t["spotify_id"], has_evidence(t, cfg), s))
    ranked.sort(key=lambda r: r[0], reverse=True)
    top = [{"id": r[1], "score": r[0], "evidence": r[2]} for r in ranked[:8]]

    if reserved:
        for total, tid, ev, s in ranked:
            if tid == reserved and total >= min_score:
                return {"pick": tid, "via": "reserved", "score": total, "breakdown": s, "ranked": top}

    for total, tid, ev, s in ranked:          # real evidence first
        if ev and total >= min_score:
            return {"pick": tid, "via": "score", "score": total, "breakdown": s, "ranked": top}
    if not cfg["confidence"].get("guessed_can_beat_evidence", False):
        for total, tid, ev, s in ranked:      # guessed only when nothing with evidence clears the bar
            if not ev and total >= min_score:
                return {"pick": tid, "via": "guessed", "score": total, "breakdown": s, "ranked": top}
    else:
        for total, tid, ev, s in ranked:
            if total >= min_score:
                return {"pick": tid, "via": "score", "score": total, "breakdown": s, "ranked": top}
    return {"pick": None, "via": None, "score": ranked[0][0] if ranked else None, "breakdown": None, "ranked": top}


def match_book(cues, tracks, cfg, settings=None, pins=None, skips=None):
    """Match every cue of one book in reading order. Earlier picks feed the repeat penalty.

    pins:  {cue_key: track_id}   user pins (always win)
    skips: {cue_key: [track_id]} tracks the user skipped at that cue (never offered again there)
    Returns {cue_key: result}.
    """
    pins, skips = pins or {}, skips or {}
    cues = sorted(cues, key=cue_sort_key)
    ctx = {"cfg": cfg, "settings": settings or {}, "history": {}}
    reservations = plan_reservations(cues, tracks, ctx)
    by_key = {cue_key(c): c for c in cues}
    results = {}
    for c in cues:
        ck = cue_key(c)
        held = held_back(c, reservations, by_key, cfg)
        r = pick_for_cue(c, tracks, ctx, exclude=held | set(skips.get(ck, [])),
                         reserved=reservations.get(ck), pinned=pins.get(ck))
        r["held_back"] = sorted(held)
        r["reserved"] = reservations.get(ck)
        results[ck] = r
        if r["pick"]:
            ctx["history"][r["pick"]] = c["chapter"]
    return results
