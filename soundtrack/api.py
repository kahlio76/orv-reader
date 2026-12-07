"""HTTP side of the soundtrack, mounted by server.py under /api/st/.

Cues are precached a few chapters ahead of where you are reading, in a background thread. Picks are
recomputed from the stored cues and tags whenever feedback or settings change. Everything lives on the
server, so the Mac and the iPhone share one cue cache and one set of picks.
"""
import queue
import threading
import time
import traceback

from . import feedback, matcher, scenes, spotify, store, tagging

BOOK = "orv"


def seed_pins():
    """Add the pins listed in config/known_pins.json once, without overwriting later choices."""
    import json
    seed = json.loads((matcher.HERE / "config" / "known_pins.json").read_text(encoding="utf-8"))["pins"]
    with store.lock:
        pins, tracks = store.pins(), store.load_tracks()
        done = set(store.read("pins_seeded.json", []))
        for key, t in seed.items():
            if key in done:
                continue
            pins.setdefault(key, t["spotify_id"])
            tracks.setdefault(t["spotify_id"], {"spotify_id": t["spotify_id"], "name": t["name"], "artists": t["artists"]})
            done.add(key)
        store.write("pins.json", pins)
        store.save_tracks(tracks)
        store.write("pins_seeded.json", sorted(done))


class Soundtrack:
    def __init__(self, chapters, book_id=BOOK):
        self.chapters = chapters
        self.book = book_id
        self.cfg = matcher.load_config()
        self._match = None
        self._mlock = threading.Lock()
        self.q = queue.Queue()
        self.queued = set()
        self.busy = None
        self.errors = []
        self.sync_state = {"running": False, "log": []}
        seed_pins()
        threading.Thread(target=self._worker, daemon=True).start()

    # ---------- state ----------

    def settings(self):
        return store.settings(self.cfg["settings_defaults"])

    def invalidate(self):
        with self._mlock:
            self._match = None

    def matches(self):
        with self._mlock:
            if self._match is None:
                tracks = list(store.load_tracks().values())
                sk = store.skips()
                self._match = matcher.match_book(store.all_cues(self.book), tracks, self.cfg, self.settings(),
                                                 pins=store.pins(), skips=sk.get("by_cue", {}))
            return self._match

    # ---------- precache ----------

    def want(self, ch):
        ahead = self.cfg["precache"]["ahead_chapters"]
        have = set(store.cached_chapters(self.book))
        for i in range(ch, min(len(self.chapters), ch + ahead + 1)):
            if i not in have and i not in self.queued:
                self.queued.add(i)
                self.q.put(i)

    def _worker(self):
        while True:
            i = self.q.get()
            self.busy = i
            try:
                cues = scenes.precache_chapter(self.book, self.chapters, i, self.cfg)
                self._outside(cues)
                self.invalidate()
            except Exception as e:
                self.errors = (self.errors + [f"ch {i}: {e}"])[-5:]
                time.sleep(5)
            finally:
                self.queued.discard(i)
                self.busy = None

    def _outside(self, cues):
        """Outside-library candidates for peak cues (or every cue, per config)."""
        if not spotify.connected():
            return
        mode = self.cfg["precache"]["propose_outside_for"]
        tracks = store.load_tracks()
        shots = []
        for key, tid in store.pins().items():
            t = tracks.get(tid)
            if not t:
                continue
            try:
                book, ch, anchor = feedback.parse_key(key)
                now = next((c["now"] for c in store.load_cues(book, ch) or [] if c["anchor"] == anchor), "")
            except ValueError:
                now = ""
            shots.append({"now": now or key, "name": t.get("name", ""), "artists": ", ".join(t.get("artists", []))})
        for c in cues:
            if mode == "peak" and not c.get("peak"):
                continue
            try:
                tagging.add_outside(scenes.propose_outside(c, shots, self.cfg))
            except Exception as e:
                self.errors = (self.errors + [f"outside: {e}"])[-5:]

    # ---------- library sync ----------

    def sync(self):
        if self.sync_state["running"]:
            return
        def run():
            st = self.sync_state
            st.update(running=True, log=[])
            steps = [("library", tagging.sync_library), ("recent plays", tagging.sync_recent)]
            if tagging.lastfm_enabled():
                steps.append(("Last.fm tags", tagging.tag_lastfm))
            steps += [("soundtrack functions", tagging.tag_ost), ("audio queue", lambda: len(tagging.audio_queue()))]
            for name, fn in steps:
                try:
                    st["log"].append(f"{name}: {fn()}")
                except Exception as e:
                    st["log"].append(f"{name}: failed ({e})")
            self.invalidate()
            st["running"] = False
        threading.Thread(target=run, daemon=True).start()

    # ---------- views ----------

    def card(self, cue, result, tracks):
        out = {k: cue.get(k) for k in ("anchor", "kind", "now", "trajectory", "peak", "spoiler_sensitive", "combat")}
        out["key"] = matcher.cue_key(cue)
        out["pick"] = None
        if result and result.get("pick"):
            t = tracks.get(result["pick"], {"spotify_id": result["pick"], "name": "(unknown track)", "artists": []})
            out["pick"] = {
                "id": t["spotify_id"], "name": t.get("name", ""), "artists": t.get("artists", []),
                "in_library": bool(t.get("in_library")), "confidence": matcher.effective_confidence(t),
                "function": t.get("function"), "via": result["via"], "score": result["score"],
                "loop": t.get("function") == "battle" and cue.get("combat") in ("brawl", "massacre"),
            }
        return out

    def status(self):
        tracks = store.load_tracks()
        tagged = [t for t in tracks.values() if matcher.effective_axes(t, self.cfg)]
        conf = {}
        for t in tagged:
            c = matcher.effective_confidence(t)
            conf[c] = conf.get(c, 0) + 1
        return {
            "spotify": {"configured": spotify.configured(), "connected": spotify.connected()},
            "lastfm": tagging.lastfm_enabled(),
            "tracks": len(tracks), "tagged": len(tagged), "by_confidence": conf,
            "cued_chapters": len(store.cached_chapters(self.book)),
            "precaching": self.busy, "queued": sorted(self.queued), "errors": self.errors,
            "sync": self.sync_state, "settings": self.settings(),
            "presets": list(self.cfg["feedback"]["correction_presets"]), "axes": self.cfg["axes"],
        }

    # ---------- routing ----------

    def handle(self, method, path, query, body):
        """Returns (status, json) or ("redirect", url)."""
        p = path[len("/api/st/"):]
        if method == "GET" and p == "status":
            return 200, self.status()
        if method == "GET" and p == "cues":
            ch = int(query.get("ch", ["0"])[0])
            if not 0 <= ch < len(self.chapters):
                return 404, {"error": "no such chapter"}
            if self.settings().get("soundtrack_on", True):
                self.want(ch)
            cues = store.load_cues(self.book, ch)
            if cues is None:
                return 200, {"ch": ch, "pending": True, "cues": []}
            m, tracks = self.matches(), store.load_tracks()
            return 200, {"ch": ch, "pending": False,
                         "cues": [self.card(c, m.get(matcher.cue_key(c)), tracks) for c in sorted(cues, key=matcher.cue_sort_key)]}
        if method == "POST" and p == "play":
            tid = body.get("id")
            if not tid:
                return 400, {"error": "id required"}
            try:
                loop = bool(body.get("loop")) or bool(self.settings().get("loop_song", True))
                return 200, {"status": spotify.play(tid, loop=loop), "loop": loop}
            except spotify.SpotifyError as e:
                return 200, {"status": "error", "error": str(e), "link": f"https://open.spotify.com/track/{tid}"}
        if method == "POST" and p == "feedback":
            try:
                feedback.record(body, self.cfg)
            except (ValueError, KeyError) as e:
                return 400, {"error": str(e)}
            self.invalidate()
            return 200, {"ok": True}
        if method == "POST" and p == "pin-now":
            np = spotify.now_playing() if spotify.connected() else None
            if not np:
                return 400, {"error": "Nothing is playing on Spotify right now."}
            with store.lock:
                tracks = store.load_tracks()
                if np["spotify_id"] not in tracks:
                    tracks[np["spotify_id"]] = dict(np, in_library=False)
                    store.save_tracks(tracks)
            feedback.record({"type": "pin", "spotify_id": np["spotify_id"], "cue_anchor": body.get("key", "")}, self.cfg)
            self.invalidate()
            return 200, {"ok": True, "track": np}
        if method == "PUT" and p == "settings":
            s = store.read("settings.json", {})
            for k in self.cfg["settings_defaults"]:
                if k in body:
                    s[k] = bool(body[k])
            store.write("settings.json", s)
            self.invalidate()
            return 200, self.settings()
        if method == "POST" and p == "sync":
            if not spotify.connected():
                return 400, {"error": "Connect Spotify first."}
            self.sync()
            return 200, {"ok": True}
        if method == "GET" and p == "login":
            try:
                return "redirect", spotify.login_url()
            except spotify.SpotifyError as e:
                return 400, {"error": str(e)}
        if method == "GET" and p == "callback":
            if "error" in query:
                return 400, {"error": query["error"][0]}
            try:
                spotify.finish_login(query.get("code", [""])[0], query.get("state", [""])[0])
            except spotify.SpotifyError as e:
                return 400, {"error": str(e)}
            self.sync()
            return "redirect", "/"
        return 404, {"error": "not found"}


def safe_handle(st, method, path, query, body):
    try:
        return st.handle(method, path, query, body)
    except Exception as e:
        traceback.print_exc()
        return 500, {"error": str(e)}
