"""Precache pass: turns chapters into scene cues (SPEC.md sections 3 and 4).

Two calls per chapter, on purpose:

1. find_cues   sees the whole chapter (lookahead). It may only choose WHERE cues go and set
               peak / spoiler_sensitive / trajectory. It never writes a mood.
2. tag_mood    runs once per cue and is handed only the text up to that cue. The mood label,
               axes and combat type come from here, so hindsight cannot reach them.
"""
import json
import re
import subprocess
import tempfile

from . import store
from .matcher import load_config

SYSTEM = (
    "You tag scenes in a novel for a soundtrack system. Use only the passages you are given. "
    "Ignore anything you may know about this story from elsewhere. Reply with one JSON object and nothing else."
)

AXES_HELP = (
    "Axes, each 0 to 10:\n"
    "- intensity: how charged the moment is\n"
    "- darkness: how grim or threatening\n"
    "- resolved: high if the moment feels settled, low if it is open or uncertain\n"
    "- swagger: cocky confidence, someone winning and enjoying it\n"
    "- goofy: slapstick, cartoonish absurdity. Smug trolling is swagger, not goofy.\n"
    "Combat, one of: brawl (even, physical back-and-forth), massacre (one side slaughtered; horror), "
    "tactical (a fight about outthinking the other side), none."
)


def run_claude(prompt, model, timeout=240):
    with tempfile.TemporaryDirectory() as td:
        r = subprocess.run(
            ["claude", "-p", "--model", model, "--tools", "", "--no-session-persistence", "--system-prompt", SYSTEM],
            input=prompt, capture_output=True, text=True, cwd=td, timeout=timeout,
        )
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "claude failed").strip()[:400])
    return r.stdout.strip()


def parse_json(text):
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        raise ValueError("no JSON in reply: " + text[:200])
    return json.loads(m.group(0))


def numbered(paragraphs, start=0):
    return "\n".join(f"[{start + i}] {p}" for i, p in enumerate(paragraphs))


# ---------- call 1: where do cues go (lookahead allowed, no mood) ----------

def cues_prompt(chapter, max_shifts):
    return (
        f"<chapter title=\"{chapter['title']}\">\n{numbered(chapter['p'])}\n</chapter>\n\n"
        "Find where the music should change in this chapter.\n"
        "- Always include paragraph 0 as kind \"chapter_start\".\n"
        f"- Add up to {max_shifts} \"mood_shift\" cues, only where the mood shifts hard. Put the cue on the paragraph "
        "where the shift begins, not after it.\n"
        "- peak: true only for the big moments (reveals, arrivals, climaxes).\n"
        "- spoiler_sensitive: true if knowing the song early would spoil the scene.\n"
        "- trajectory: a few words on where things are heading from this cue (e.g. \"escalating\", \"a turn is coming\"). "
        "Keep it vague. Never name what happens.\n"
        "Do not describe the mood. Another step does that.\n"
        "Reply: {\"cues\": [{\"p\": 0, \"kind\": \"chapter_start\", \"peak\": false, \"spoiler_sensitive\": false, \"trajectory\": \"...\"}]}"
    )


# ---------- call 2: mood at the cue (text up to the cue only) ----------

def mood_context(chapters, ch_index, p_index, prev_paragraphs):
    """The only text the mood call ever sees: the tail of the previous chapter plus this chapter up to
    and including the cue paragraph."""
    parts = []
    if ch_index > 0 and prev_paragraphs > 0:
        prev = chapters[ch_index - 1]
        parts.append(f"<earlier title=\"{prev['title']}\">\n" + "\n".join(prev["p"][-prev_paragraphs:]) + "\n</earlier>")
    cur = chapters[ch_index]
    parts.append(f"<chapter title=\"{cur['title']}\">\n" + "\n".join(cur["p"][: p_index + 1]) + "\n</chapter>")
    return "\n\n".join(parts)


def mood_prompt(context_text):
    return (
        f"{context_text}\n\n"
        "The reader has just read the last paragraph above. Judge the mood right now, from the reader's point of "
        "view at this moment, using only what is above. No hindsight: if a strange thing just appeared and its meaning "
        "is not known yet, the mood is confusion or dread, not what it later turns out to be.\n\n"
        f"{AXES_HELP}\n\n"
        "Reply: {\"now\": \"2 to 4 word mood label\", \"axes\": {\"intensity\": 0, \"darkness\": 0, \"resolved\": 0, "
        "\"swagger\": 0, \"goofy\": 0}, \"combat\": \"none\"}"
    )


def clamp_axes(axes, cfg):
    out = {}
    for a in cfg["axes"]:
        try:
            out[a] = max(0.0, min(10.0, float(axes.get(a, 5))))
        except (TypeError, ValueError):
            out[a] = 5.0
    return out


def precache_chapter(book_id, chapters, ch_index, cfg=None, force=False):
    """Build and save cues for one chapter. Returns the cue list."""
    cfg = cfg or load_config()
    pc = cfg["precache"]
    if not force:
        have = store.load_cues(book_id, ch_index)
        if have is not None:
            return have
    ch = chapters[ch_index]
    n_par = len(ch["p"])
    raw = parse_json(run_claude(cues_prompt(ch, pc["max_mood_shifts_per_chapter"]), pc["model_cues"]))
    spots, seen = [], set()
    for c in raw.get("cues", []):
        try:
            p = int(c.get("p", 0))
        except (TypeError, ValueError):
            continue
        if not 0 <= p < n_par or p in seen:
            continue
        seen.add(p)
        spots.append({"p": p, "kind": "chapter_start" if p == 0 else "mood_shift",
                      "peak": bool(c.get("peak")), "spoiler_sensitive": bool(c.get("spoiler_sensitive")),
                      "trajectory": str(c.get("trajectory") or "")[:60]})
    if 0 not in seen:
        spots.append({"p": 0, "kind": "chapter_start", "peak": False, "spoiler_sensitive": False, "trajectory": ""})
    spots.sort(key=lambda s: s["p"])
    spots = [s for s in spots if s["p"] == 0][:1] + [s for s in spots if s["p"] != 0][: pc["max_mood_shifts_per_chapter"]]

    cues = []
    for s in spots:
        ctx = mood_context(chapters, ch_index, s["p"], pc["context_paragraphs_prev_chapter"])
        m = parse_json(run_claude(mood_prompt(ctx), pc["model_mood"]))
        combat = m.get("combat") if m.get("combat") in ("brawl", "massacre", "tactical", "none") else "none"
        cues.append({
            "book_id": book_id, "chapter": ch_index, "anchor": f"p{s['p']}", "kind": s["kind"],
            "now": str(m.get("now") or "")[:40], "trajectory": s["trajectory"],
            "axes": clamp_axes(m.get("axes") or {}, cfg), "combat": combat,
            "peak": s["peak"], "spoiler_sensitive": s["spoiler_sensitive"],
            "reserved_track": None, "pinned_track": None,
        })
    store.save_cues(book_id, ch_index, cues)
    return cues


# ---------- outside-library candidates (section 5.9) ----------

def outside_prompt(cue, pins_examples):
    shots = "\n".join(f"- scene \"{p['now']}\" -> \"{p['name']}\" by {p['artists']}" for p in pins_examples[:8])
    return (
        "Suggest songs on Spotify that fit a scene in a novel by how they FEEL (sound and energy), not by title or lyrics.\n"
        f"Scene mood: \"{cue['now']}\". Axes 0-10: {json.dumps(cue['axes'])}. Combat: {cue['combat']}. "
        f"Big moment: {bool(cue.get('peak'))}.\n"
        + (f"The reader's own picks, to show their taste:\n{shots}\n" if shots else "")
        + "Reply: {\"candidates\": [{\"name\": \"...\", \"artist\": \"...\", \"axes\": {\"intensity\": 0, \"darkness\": 0, "
        "\"resolved\": 0, \"swagger\": 0, \"goofy\": 0}}]} with at most 3 candidates."
    )


def propose_outside(cue, pins_examples, cfg=None):
    cfg = cfg or load_config()
    out = parse_json(run_claude(outside_prompt(cue, pins_examples), cfg["precache"]["model_cues"]))
    return out.get("candidates", [])[: cfg["precache"]["outside_candidates_per_cue"]]
