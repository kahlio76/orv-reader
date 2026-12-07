"""Command line for the soundtrack. Run from the reader folder:

    python3 -m soundtrack.cli spotify-setup <client_id>   save your Spotify app's Client ID
    python3 -m soundtrack.cli lastfm-setup <api_key>      save a Last.fm API key
    python3 -m soundtrack.cli sync                        library, recent plays, Last.fm, OST functions
    python3 -m soundtrack.cli precache 365 380            build cues for chapters 365..380 (book numbers)
    python3 -m soundtrack.cli picks 365                   show cues and picks for one chapter
    python3 -m soundtrack.cli status
"""
import json
import sys
from pathlib import Path

from . import matcher, scenes, spotify, store, tagging
from .api import seed_pins

ROOT = Path(__file__).resolve().parent.parent


def chapters():
    idx = json.loads((ROOT / "data" / "index.json").read_text(encoding="utf-8"))
    return idx, [json.loads((ROOT / "data" / "ch" / f"{e['i']:04d}.json").read_text(encoding="utf-8")) for e in idx]


def to_index(idx, n):
    return next((e["i"] for e in idx if e["n"] == n), n - 1)


def main(argv):
    if not argv:
        print(__doc__)
        return
    cmd, args = argv[0], argv[1:]
    if cmd == "spotify-setup":
        store.write("spotify.json", {"client_id": args[0].strip(), "redirect_uri": spotify.DEFAULT_REDIRECT})
        print("Saved. Start the reader, open Aa > soundtrack > [connect].")
        print("In the Spotify dashboard, the app's Redirect URI must be exactly:", spotify.DEFAULT_REDIRECT)
    elif cmd == "lastfm-setup":
        import getpass
        key = (args[0] if args else getpass.getpass("Paste your Last.fm API key, then press Return: ")).strip().strip("<>")
        if len(key) != 32 or any(c not in "0123456789abcdef" for c in key.lower()):
            print("That doesn't look like a Last.fm API key (32 letters and digits). Nothing saved.")
            return
        store.write("lastfm.json", {"api_key": key})
        print("Saved.")
    elif cmd == "sync":
        print("library:", tagging.sync_library())
        print("recent plays:", tagging.sync_recent())
        if tagging.lastfm_enabled():
            print("Last.fm tagged:", tagging.tag_lastfm())
        print("OST functions:", tagging.tag_ost())
        print("audio queue:", len(tagging.audio_queue()), "songs waiting for capture")
    elif cmd == "precache":
        idx, chs = chapters()
        lo = to_index(idx, int(args[0]))
        hi = to_index(idx, int(args[1])) if len(args) > 1 else lo
        cfg = matcher.load_config()
        for i in range(lo, hi + 1):
            cues = scenes.precache_chapter("orv", chs, i, cfg, force="--force" in args)
            print(f"ch {idx[i]['n']}: " + " | ".join(f"{c['anchor']} {c['now']}{' (peak)' if c['peak'] else ''}" for c in cues))
    elif cmd == "picks":
        idx, _ = chapters()
        i = to_index(idx, int(args[0]))
        seed_pins()
        cfg = matcher.load_config()
        tracks = store.load_tracks()
        res = matcher.match_book(store.all_cues("orv"), list(tracks.values()), cfg, store.settings(cfg["settings_defaults"]),
                                 pins=store.pins(), skips=store.skips().get("by_cue", {}))
        for c in store.load_cues("orv", i) or []:
            r = res.get(matcher.cue_key(c), {})
            t = tracks.get(r.get("pick") or "", {})
            print(f"{c['anchor']:>5}  now: {c['now']:<24} axes {c['axes']}  combat {c['combat']}  peak {c['peak']}")
            print(f"       -> {t.get('name', '(keep current track)')}  via {r.get('via')}  score {r.get('score')}")
    elif cmd == "status":
        cfg = matcher.load_config()
        tracks = store.load_tracks().values()
        conf = {}
        for t in tracks:
            if matcher.effective_axes(t, cfg):
                c = matcher.effective_confidence(t)
                conf[c] = conf.get(c, 0) + 1
        print("spotify:", "connected" if spotify.connected() else "set up, not connected" if spotify.configured() else "not set up")
        print("last.fm:", "on" if tagging.lastfm_enabled() else "off for mood tags")
        print("tracks:", len(tracks), "tagged by confidence:", conf)
        print("cued chapters:", len(store.cached_chapters("orv")), "pins:", len(store.pins()))
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
