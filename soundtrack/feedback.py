"""Feedback from the song card (SPEC.md section 7). Shape: schemas/feedback.schema.json.

wrong_vibe      {spotify_id, cue_anchor, axis, target: "track"|"scene", direction: "too_high"|"too_low"}
tag_correction  {spotify_id, correction: {axis: value}} or {spotify_id, preset: "chill"}
pin             {spotify_id, cue_anchor}
skip            {spotify_id, cue_anchor}

cue_anchor here is the full cue key "<book>:<chapter>:<anchor>".
"""
import time

from . import store


def parse_key(key):
    book, ch, anchor = key.split(":", 2)
    return book, int(ch), anchor


def apply_tag_correction(track, correction, cfg):
    user = dict(track.get("user_axes") or {})
    for a, v in correction.items():
        if a in cfg["axes"]:
            user[a] = max(0.0, min(10.0, float(v)))
    track = dict(track)
    track["user_axes"] = user
    srcs = list(track.get("sources") or [])
    if "user" not in srcs:
        srcs.insert(0, "user")
    track["sources"] = srcs
    return track


def validate(fb):
    if fb.get("type") not in ("wrong_vibe", "tag_correction", "pin", "skip"):
        raise ValueError("unknown feedback type")
    if not fb.get("spotify_id"):
        raise ValueError("spotify_id is required")
    if fb["type"] in ("wrong_vibe", "pin", "skip") and not fb.get("cue_anchor"):
        raise ValueError("cue_anchor is required")


def record(fb, cfg):
    validate(fb)
    fb = dict(fb, ts=int(time.time()))
    store.append_log("feedback.jsonl", fb)
    kind, tid = fb["type"], fb["spotify_id"]
    step = cfg["feedback"]["wrong_vibe_step"]

    with store.lock:
        if kind == "tag_correction":
            corr = fb.get("correction") or cfg["feedback"]["correction_presets"].get(fb.get("preset", ""), {})
            if not corr:
                raise ValueError("no correction given")
            tracks = store.load_tracks()
            tracks[tid] = apply_tag_correction(tracks.get(tid, {"spotify_id": tid}), corr, cfg)
            store.save_tracks(tracks)

        elif kind == "wrong_vibe":
            axis = fb.get("axis")
            if axis not in cfg["axes"]:
                raise ValueError("axis must be one of " + ", ".join(cfg["axes"]))
            sign = -1 if fb.get("direction", "too_high") == "too_high" else 1
            if fb.get("target", "track") == "scene":
                book, ch, anchor = parse_key(fb["cue_anchor"])
                cues = store.load_cues(book, ch) or []
                for c in cues:
                    if c["anchor"] == anchor:
                        c["axes"][axis] = max(0.0, min(10.0, float(c["axes"].get(axis, 5)) + sign * step))
                store.save_cues(book, ch, cues)
            else:
                tracks = store.load_tracks()
                t = tracks.get(tid, {"spotify_id": tid})
                cur = (t.get("user_axes") or {}).get(axis, (t.get("axes") or {}).get(axis, 5))
                tracks[tid] = apply_tag_correction(t, {axis: float(cur) + sign * step}, cfg)
                store.save_tracks(tracks)

        elif kind == "pin":
            pins = store.pins()
            pins[fb["cue_anchor"]] = tid
            store.write("pins.json", pins)

        elif kind == "skip":
            sk = store.skips()
            sk["by_cue"].setdefault(fb["cue_anchor"], [])
            if tid not in sk["by_cue"][fb["cue_anchor"]]:
                sk["by_cue"][fb["cue_anchor"]].append(tid)
            sk["by_track"][tid] = sk["by_track"].get(tid, 0) + 1
            store.write("skips.json", sk)
            tracks = store.load_tracks()
            t = tracks.get(tid)
            # Skips teach baggage: a soundtrack piece the user keeps skipping is welded to some other moment.
            if t and t.get("function") in ("battle", "story") and sk["by_track"][tid] >= cfg["baggage_skip_threshold"]:
                t["baggage_learned"] = True
                store.save_tracks(tracks)
    return fb
