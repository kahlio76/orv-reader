"""Spotify Web API: PKCE login, saved library, recently played, playback (Premium).

Only endpoints still open to new apps are used (SPEC.md section 8): no Audio Features, Audio Analysis,
Recommendations, Related Artists, Featured Playlists or previews.

Setup: create an app at https://developer.spotify.com/dashboard, add the redirect URI
http://127.0.0.1:8787/api/st/callback, and save the Client ID with
    python3 -m soundtrack.cli spotify-setup <client_id>
PKCE means no client secret is needed or stored.
"""
import base64
import hashlib
import json
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import store

AUTH = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"
SCOPES = ("user-library-read user-read-recently-played user-read-playback-state "
          "user-modify-playback-state user-read-currently-playing")
DEFAULT_REDIRECT = "http://127.0.0.1:8787/api/st/callback"

_pending = {}


class SpotifyError(Exception):
    def __init__(self, status, msg):
        super().__init__(f"Spotify {status}: {msg}")
        self.status = status


def app_config():
    return store.read("spotify.json", {})


def configured():
    return bool(app_config().get("client_id"))


def connected():
    return bool(store.read("spotify_token.json", {}).get("refresh_token"))


def login_url():
    cfg = app_config()
    if not cfg.get("client_id"):
        raise SpotifyError(0, "no Client ID saved yet. Run: python3 -m soundtrack.cli spotify-setup <client_id>")
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    _pending[state] = verifier
    q = {"client_id": cfg["client_id"], "response_type": "code", "redirect_uri": cfg.get("redirect_uri", DEFAULT_REDIRECT),
         "code_challenge_method": "S256", "code_challenge": challenge, "scope": SCOPES, "state": state}
    return AUTH + "?" + urllib.parse.urlencode(q)


def _token_request(form):
    data = urllib.parse.urlencode(form).encode()
    req = urllib.request.Request(TOKEN_URL, data=data, headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            tok = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise SpotifyError(e.code, e.read().decode(errors="replace")[:300])
    tok["expires_at"] = time.time() + tok.get("expires_in", 3600) - 60
    old = store.read("spotify_token.json", {})
    if "refresh_token" not in tok and old.get("refresh_token"):
        tok["refresh_token"] = old["refresh_token"]
    store.write("spotify_token.json", tok)
    return tok


def finish_login(code, state):
    verifier = _pending.pop(state, None)
    if not verifier:
        raise SpotifyError(0, "login expired or state mismatch, start again")
    cfg = app_config()
    return _token_request({"grant_type": "authorization_code", "code": code, "client_id": cfg["client_id"],
                           "redirect_uri": cfg.get("redirect_uri", DEFAULT_REDIRECT), "code_verifier": verifier})


def access_token():
    tok = store.read("spotify_token.json", {})
    if not tok.get("refresh_token"):
        raise SpotifyError(401, "not connected to Spotify")
    if time.time() >= tok.get("expires_at", 0):
        tok = _token_request({"grant_type": "refresh_token", "refresh_token": tok["refresh_token"],
                              "client_id": app_config()["client_id"]})
    return tok["access_token"]


def call(method, path, params=None, body=None, tries=4):
    url = (path if path.startswith("http") else API + path)
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    data = json.dumps(body).encode() if body is not None else (b"" if method in ("PUT", "POST") else None)
    for attempt in range(tries):
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": "Bearer " + access_token(), "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                raw = r.read()
                try:
                    return json.loads(raw) if raw.strip() else {}
                except ValueError:      # player endpoints can answer with a non-JSON body
                    return {}
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < tries - 1:
                time.sleep(min(30, int(e.headers.get("Retry-After") or 2)))
                continue
            msg = e.read().decode(errors="replace")[:300]
            raise SpotifyError(e.code, msg)
    raise SpotifyError(429, "rate limited")


# ---------- library ----------

def saved_tracks():
    out, url = [], "/me/tracks?limit=50"
    while url:
        page = call("GET", url)
        for it in page.get("items", []):
            t = it.get("track") or {}
            if t.get("id"):
                out.append(slim(t, added_at=it.get("added_at")))
        url = page.get("next")
    return out


def recently_played():
    page = call("GET", "/me/player/recently-played", {"limit": 50})
    return [{"played_at": it["played_at"], **slim(it["track"])} for it in page.get("items", []) if it.get("track", {}).get("id")]


def artist_genres(artist_ids):
    """Genres are metadata: used only for the out-of-world check, never for mood."""
    out = {}
    ids = list(dict.fromkeys(artist_ids))
    for i in range(0, len(ids), 50):
        chunk = ids[i:i + 50]
        try:
            for a in call("GET", "/artists", {"ids": ",".join(chunk)}).get("artists", []):
                if a:
                    out[a["id"]] = a.get("genres", [])
        except SpotifyError as e:
            if e.status not in (403, 404):
                raise
            # Batch lookup is closed to new apps. Single lookups still answer, but without genres,
            # so one probe tells us whether walking every artist would learn anything.
            try:
                probe = call("GET", f"/artists/{chunk[0]}")
            except SpotifyError:
                return {}
            if "genres" not in probe:
                return {}
            for aid in chunk:
                try:
                    out[aid] = call("GET", f"/artists/{aid}").get("genres", [])
                except SpotifyError:
                    out[aid] = []
    return out


def search_track(name, artist):
    q = f'track:"{name}" artist:"{artist}"'
    items = call("GET", "/search", {"q": q, "type": "track", "limit": 1}).get("tracks", {}).get("items", [])
    return slim(items[0]) if items else None


def slim(t, **extra):
    return {"spotify_id": t["id"], "name": t.get("name", ""), "artists": [a["name"] for a in t.get("artists", [])],
            "artist_ids": [a["id"] for a in t.get("artists", []) if a.get("id")],
            "album": (t.get("album") or {}).get("name", ""), "duration_ms": t.get("duration_ms"), **extra}


# ---------- playback ----------

def _front_app():
    """Bundle id of the app in front, via lsappinfo (needs no permissions)."""
    try:
        asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True, timeout=5).stdout.strip()
        info = subprocess.run(["lsappinfo", "info", "-only", "bundleid", asn], capture_output=True, text=True, timeout=5).stdout
        m = re.search(r'bundleID="([^"]+)"', info)
        return m.group(1) if m else None
    except (OSError, subprocess.SubprocessError):
        return None


def play_local(track_id):
    """Drive the Spotify app on this Mac with AppleScript. Used when the Web API accepts a play
    request but the player refuses it. Spotify jumps to the front when told to play, so the app
    you were in gets focus back right after."""
    if sys.platform != "darwin":
        return None
    front = _front_app()
    uri = f"spotify:track:{track_id}"
    ok = False
    for attempt in range(3):
        # Spotify sometimes keeps going in the album it was already playing instead of switching,
        # so check what actually started and ask again if it is the wrong song.
        pre = "pause\n" if attempt else ""
        r = subprocess.run(["osascript", "-e", f'tell application "Spotify"\n{pre}play track "{uri}"\nend tell'],
                           capture_output=True, text=True, timeout=15)
        if r.returncode != 0:
            break
        for _ in range(8):
            time.sleep(0.25)
            cur = subprocess.run(["osascript", "-e", 'tell application "Spotify" to return id of current track'],
                                 capture_output=True, text=True, timeout=5).stdout.strip()
            if cur == uri:
                ok = True
                break
        if ok:
            break
    if front and front != "com.spotify.client":
        subprocess.run(["osascript", "-e", f'tell application id "{front}" to activate'],
                       capture_output=True, text=True, timeout=10)
    return "playing" if ok else None


class LoopKeeper:
    """Keeps one song on repeat in the Mac's Spotify app.

    Spotify's own repeat can't be trusted here: AppleScript 'repeating' repeats the whole album, and
    the Web API's repeat-one is reported as on while the desktop app still moves to the next song.
    So a watcher checks every second and jumps back to the start just before the song ends. If the
    user picks a different song in Spotify, looping stops."""

    SCRIPT = ('tell application "Spotify"\nif it is not running then return "off"\n'
              'return (id of current track) & "|" & (player position as string) & "|" & '
              '((duration of current track) / 1000 as string) & "|" & (player state as string)\nend tell')

    def __init__(self):
        self.target = None
        self.last = (0.0, 0.0)
        self.lock = threading.Lock()
        threading.Thread(target=self._run, daemon=True).start()

    def start(self, track_id):
        with self.lock:
            self.target, self.last = track_id, (0.0, 0.0)

    def stop(self):
        with self.lock:
            self.target = None

    def _osa(self, script):
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else ""

    def _run(self):
        while True:
            time.sleep(1.0)
            with self.lock:
                target = self.target
            if not target:
                continue
            try:
                parts = self._osa(self.SCRIPT).split("|")
                if len(parts) != 4:
                    continue
                uri, pos, dur, state = parts[0], float(parts[1].replace(",", ".")), float(parts[2].replace(",", ".")), parts[3]
                if uri == f"spotify:track:{target}":
                    if state == "playing" and dur > 0 and pos >= dur - 1.6:
                        self._osa('tell application "Spotify" to set player position to 0')
                    self.last = (pos, dur)
                elif self.last[1] and self.last[0] >= self.last[1] - 4:
                    play_local(target)            # it slipped onto the next song at the end: bring it back
                    self.last = (0.0, 0.0)
                else:
                    self.stop()                   # the user chose another song
            except (ValueError, OSError, subprocess.SubprocessError):
                continue


_keeper = None


def set_loop(track_id, loop):
    global _keeper
    if sys.platform != "darwin":
        return
    if _keeper is None:
        _keeper = LoopKeeper()
    if loop:
        _keeper.start(track_id)
    else:
        _keeper.stop()


def _started(track_id, wait=2.0):
    end = time.time() + wait
    while time.time() < end:
        time.sleep(0.5)
        try:
            p = call("GET", "/me/player/currently-playing")
        except SpotifyError:
            return False
        if p and p.get("is_playing") and (p.get("item") or {}).get("id") == track_id:
            return True
    return False


def app_running():
    if sys.platform != "darwin":
        return False
    return subprocess.run(["pgrep", "-x", "Spotify"], capture_output=True).returncode == 0


def play(track_id, loop=False):
    """Start a track. On this Mac with the Spotify app open, drive the app directly: the Web API's play
    request was unreliable with the desktop app (it resumed the album at another song). Otherwise use
    the Web API on the active device. Returns a short status string."""
    if app_running() and play_local(track_id):
        set_loop(track_id, loop)
        return "playing"
    try:
        status = _play_api(track_id, loop)
    except SpotifyError:
        status = "error"
    if status == "playing" and _started(track_id):
        set_loop(track_id, loop)
        return "playing"
    local = play_local(track_id)
    if local:
        set_loop(track_id, loop)
        return local
    if status == "error":
        raise SpotifyError(0, "Spotify would not start playback, and the Spotify app is not reachable on this Mac")
    return status if status != "playing" else "not_started"


def _play_api(track_id, loop=False):
    try:
        call("PUT", "/me/player/play", body={"uris": [f"spotify:track:{track_id}"]})
    except SpotifyError as e:
        if e.status == 404:
            devs = call("GET", "/me/player/devices").get("devices", [])
            if not devs:
                return "no_device"
            call("PUT", "/me/player/play", {"device_id": devs[0]["id"]}, {"uris": [f"spotify:track:{track_id}"]})
        else:
            raise
    return "playing"


def now_playing():
    try:
        r = call("GET", "/me/player/currently-playing")
    except SpotifyError:
        return None
    item = (r or {}).get("item")
    return slim(item) if item and item.get("id") else None
