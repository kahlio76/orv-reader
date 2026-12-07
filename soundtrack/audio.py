"""Overnight audio tagging ("heard" tags, docs/tagging-pipeline.md).

For each song: play it in the Spotify app, seek to a few points, capture ~20 s of Spotify's own audio at
each through capture/spotify-tap (ScreenCaptureKit), and score the audio with CLAP against text prompts
(config/audio.json). The audio lives only in memory: no audio is ever written to disk. What is stored is
a 512-number CLAP embedding per song plus the axis scores.

Run with the audio venv (see soundtrack/README.md):
    soundtrack/overnight.sh                    # whole queue, until done or --until
    soundtrack/overnight.sh --limit 5          # quick test
    soundtrack/overnight.sh --ids <id>,<id>    # specific songs
    .venv-audio/bin/python -m soundtrack.audio recalibrate
"""
import argparse
import datetime as dt
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from . import store, tagging
from .matcher import load_config

HERE = Path(__file__).resolve().parent
ACFG = json.loads((HERE / "config" / "audio.json").read_text(encoding="utf-8"))
TAP = HERE / "capture" / "spotify-tap"
RATE = 48_000


# ---------- Spotify app control (AppleScript) ----------

def osa(script):
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[:200])
    return r.stdout.strip()


def spotify(cmd):
    return osa(f'tell application "Spotify"\n{cmd}\nend tell')


def start_track(track_id):
    spotify(f'set repeating to false\nset shuffling to false\nplay track "spotify:track:{track_id}"')
    for _ in range(20):
        time.sleep(0.3)
        try:
            if spotify("return id of current track") == f"spotify:track:{track_id}" and \
                    spotify("return player state as string") == "playing":
                return True
        except RuntimeError:
            pass
    return False


def capture(seconds):
    r = subprocess.run([str(TAP), str(seconds)], capture_output=True, timeout=seconds + 30)
    if r.returncode != 0:
        raise RuntimeError(f"spotify-tap exit {r.returncode}: {r.stderr.decode(errors='replace')[:200]}")
    return np.frombuffer(r.stdout, dtype="<f4").copy()


def listen(track_id, duration_ms):
    """Returns a list of mono 48 kHz float32 clips, or [] if the song would not play."""
    c = ACFG["capture"]
    dur = (duration_ms or 0) / 1000
    if not start_track(track_id):
        return []
    clip = min(c["clip_seconds"], max(5, dur / 4)) if dur else c["clip_seconds"]
    clips = []
    for frac in c["points"]:
        pos = max(0.0, min(dur - clip - 1, dur * frac)) if dur else 0
        spotify(f"set player position to {pos:.1f}")
        time.sleep(c["settle_seconds"])
        a = capture(clip)
        if float(np.sqrt(np.mean(a ** 2))) >= c["min_rms"]:
            clips.append(a)
    spotify("pause")
    return clips


# ---------- CLAP ----------

class Clap:
    def __init__(self):
        import torch
        from transformers import ClapModel, ClapProcessor
        self.torch = torch
        self.dev = "mps" if torch.backends.mps.is_available() else "cpu"
        self.model = ClapModel.from_pretrained(ACFG["model"]).to(self.dev).eval()
        self.proc = ClapProcessor.from_pretrained(ACFG["model"])
        self.text = {}
        groups = dict(ACFG["prompts"], vocals=ACFG["vocals"])
        for axis, pn in groups.items():
            self.text[axis] = {k: self._text(v) for k, v in pn.items()}

    def _norm(self, x):
        if not self.torch.is_tensor(x):      # transformers 5 returns an output object
            x = x.pooler_output
        return x / x.norm(dim=-1, keepdim=True)

    def _text(self, prompts):
        with self.torch.no_grad():
            t = self.proc(text=prompts, return_tensors="pt", padding=True)
            t = {k: v.to(self.dev) for k, v in t.items()}
            return self._norm(self.model.get_text_features(**t))

    def embed(self, clips):
        win = int(ACFG["capture"]["window_seconds"] * RATE)
        windows = []
        for a in clips:
            for i in range(0, max(1, len(a) - win // 2), win):
                w = a[i:i + win]
                if len(w) >= win // 2:
                    windows.append(w)
        with self.torch.no_grad():
            try:
                x = self.proc(audio=windows, sampling_rate=RATE, return_tensors="pt")   # transformers 5
            except TypeError:
                x = self.proc(audios=windows, sampling_rate=RATE, return_tensors="pt")  # transformers 4
            x = {k: v.to(self.dev) for k, v in x.items()}
            e = self._norm(self.model.get_audio_features(**x)).mean(dim=0, keepdim=True)
        return self._norm(e)

    def raw_scores(self, emb):
        out = {}
        for axis, t in self.text.items():
            pos = (emb @ t["pos"].T).mean().item()
            neg = (emb @ t["neg"].T).mean().item()
            out[axis] = round(pos - neg, 5)
        return out


# ---------- calibration: raw CLAP scores -> 0..10 ----------

def calibrate(heard):
    """heard: {track_id: raw dict}. Returns {track_id: axes}. Library median -> 5, spread -> target_sd."""
    cal, axes = ACFG["calibration"], load_config()["axes"]
    stats = {}
    for a in axes:
        vals = np.array([r[a] for r in heard.values() if a in r])
        if len(vals) >= cal["min_songs"]:
            sd = float(vals.std()) or 1e-6
            stats[a] = (float(np.median(vals)), cal["target_sd"] / sd)
        else:
            stats[a] = (cal["fallback_center"], cal["fallback_scale"])
    out = {}
    for tid, r in heard.items():
        out[tid] = {a: round(float(np.clip(5 + (r[a] - stats[a][0]) * stats[a][1], 0, 10)), 2) for a in axes}
    return out


def recalibrate():
    with store.lock:
        tracks = store.load_tracks()
        heard = {tid: t["evidence"]["heard"]["raw"] for tid, t in tracks.items()
                 if (t.get("evidence") or {}).get("heard", {}).get("raw")}
        for tid, ax in calibrate(heard).items():
            t = tracks[tid]
            t["evidence"]["heard"]["axes"] = ax
            tracks[tid] = tagging.retag(t)
        store.save_tracks(tracks)
    return len(heard)


def save(track_id, raw, emb):
    feats = store.read("audio_features.json", {})
    feats[track_id] = [round(float(v), 4) for v in emb.squeeze().tolist()]
    store.write("audio_features.json", feats)
    with store.lock:
        tracks = store.load_tracks()
        t = tracks.get(track_id)
        if t is None:
            return
        ev = t.setdefault("evidence", {})
        ev["heard"] = {"raw": raw, "model": ACFG["model"], "at": dt.date.today().isoformat()}
        if raw.get("vocals") is not None:
            t["has_vocals"] = raw["vocals"] > 0
        tracks[track_id] = t
        store.save_tracks(tracks)


# ---------- runner ----------

def queue(ids=None):
    tracks = store.load_tracks()
    if ids:
        return [i for i in ids if i in tracks]
    order = tagging.audio_queue()
    return [i for i in order if not (tracks[i].get("evidence") or {}).get("heard")
            and not (tracks[i].get("evidence") or {}).get("heard_failed")
            and tracks[i].get("in_library")]


def run(args):
    if not TAP.exists():
        sys.exit("capture/spotify-tap is not built. See soundtrack/README.md.")
    osa('tell application "Spotify" to activate')
    todo = queue(args.ids.split(",") if args.ids else None)
    if args.limit:
        todo = todo[: args.limit]
    stop_at = None
    if args.until:
        h, m = map(int, args.until.split(":"))
        now = dt.datetime.now()
        stop_at = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if stop_at <= now:
            stop_at += dt.timedelta(days=1)
    print(f"{len(todo)} songs to listen to. Loading {ACFG['model']}…", flush=True)
    clap = Clap()
    was_muted = osa("output muted of (get volume settings)") == "true"
    if not args.audible:
        osa("set volume with output muted")
    tracks = store.load_tracks()
    done = 0
    try:
        for n, tid in enumerate(todo, 1):
            if stop_at and dt.datetime.now() >= stop_at:
                print("Stopping: reached --until time.", flush=True)
                break
            t = tracks.get(tid, {})
            label = f"{t.get('name', tid)} — {', '.join(t.get('artists', []))}"
            try:
                clips = listen(tid, t.get("duration_ms"))
            except Exception as e:
                print(f"[{n}/{len(todo)}] {label}: capture failed ({e})", flush=True)
                if "exit 4" in str(e) or "exit 2" in str(e):
                    raise
                continue
            if not clips:
                store.update_track(tid, evidence=dict(t.get("evidence") or {}, heard_failed=True))
                print(f"[{n}/{len(todo)}] {label}: would not play, skipped", flush=True)
                continue
            emb = clap.embed(clips)
            raw = clap.raw_scores(emb)
            save(tid, raw, emb)
            done += 1
            if done % 25 == 0 or n == len(todo):
                recalibrate()
            print(f"[{n}/{len(todo)}] {label}: " + " ".join(f"{k} {v:+.3f}" for k, v in raw.items()), flush=True)
    finally:
        try:
            spotify("pause")
        except Exception:
            pass
        if not was_muted and not args.audible:
            osa("set volume without output muted")
        recalibrate()
    print(f"Done: {done} songs heard.", flush=True)


def main(argv):
    ap = argparse.ArgumentParser(prog="soundtrack.audio")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--limit", type=int)
    r.add_argument("--ids")
    r.add_argument("--until", help="stop at this local time, e.g. 07:30")
    r.add_argument("--audible", action="store_true", help="don't mute the Mac while listening")
    sub.add_parser("recalibrate")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        run(a)
    else:
        print("recalibrated", recalibrate(), "songs")


if __name__ == "__main__":
    main(sys.argv[1:])
