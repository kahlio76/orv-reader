# Soundtrack

Plays music that fits the scene while you read. At each chapter start, and wherever the mood shifts hard,
a small black-and-white card appears with the mood (`now:`), where things are heading (`next:`), and a song
that starts playing on Spotify. Songs come mostly from your own saved library. Full design: `docs/SPEC.md`.

## Set up (once)

1. **Spotify app.** At https://developer.spotify.com/dashboard create an app, select Web API, and add this
   Redirect URI exactly: `http://127.0.0.1:8787/api/st/callback`. Copy its Client ID, then:

       python3 -m soundtrack.cli spotify-setup <client_id>

   Start the reader on the Mac, open **Aa**, and under `// soundtrack` press **[connect]**. Playback needs Premium.
2. **Last.fm** is off for mood tags (too unreliable); songs are tagged by sound instead, see below.
   The code is kept: set `use_for_mood` to true in `config/tag_lexicon.json` and save a key to use it again.
3. **Sync.** Press **[sync library]** in the Aa menu, or run `python3 -m soundtrack.cli sync`.
4. The cue pass uses the `claude` command line. If it says the login expired, run `claude` once and log in.

## How it works

- **Cues** are built a few chapters ahead of where you are reading (`precache.ahead_chapters`). One call finds
  where cues go. A second call per cue tags the mood and only gets the text up to that cue, so it can't use hindsight.
- **Tags** for songs come from listening to them (`heard`, see Audio tagging) and soundtrack lookups for
  battle/story function. A song's title never sets its mood. Untagged songs are never picked.
- **Matcher** (`matcher.py`) scores every tagged song. All weights are in `config/scoring.json`. If nothing clears
  `min_score`, no card appears and whatever is playing keeps playing.
- **Card:** tap to show the song. Use `[skip]`, `[wrong vibe]` (song or scene, which axis), `[fix tag]`
  ("this is chill, not menacing", which overrides everything) and `[pin]` (this song, or whatever is playing).
  Spoiler-sensitive cues stay folded as `♪ ···` until you read past them.
- **Settings** under Aa: music on/off, commentary vs in-world mode, autoplay, song name on tap.

Everything is stored in `state/soundtrack/` on the server, so the Mac and iPhone share cues, tags and pins.

## Commands

    python3 -m soundtrack.cli status
    python3 -m soundtrack.cli precache 365 380     # build cues for book chapters 365 to 380
    python3 -m soundtrack.cli picks 365            # show cues and picks for a chapter
    python3 -m unittest discover -s soundtrack/tests -t .

## Audio tagging (overnight)

Songs are tagged by listening to them. `overnight.sh` plays each song
in the Spotify app with the Mac muted, captures about 20 seconds at three points (Spotify's audio only, kept
in memory, never saved), and scores it with LAION's CLAP model against the mood prompts in `config/audio.json`.
About a minute per song: a 1,600-song library takes 3 or 4 nights. It skips songs it already heard, so
just run it again each night.

One-time setup (from the reader folder):

    /opt/homebrew/bin/python3.14 -m venv .venv-audio
    .venv-audio/bin/pip install torch "transformers<5" numpy
    swiftc -O -parse-as-library -o soundtrack/capture/spotify-tap soundtrack/capture/SpotifyTap.swift

The first capture asks for Screen & System Audio Recording permission for the app you run it from.

Each night: open Spotify, turn on **Spotify menu > Private Session** (so the plays don't touch your
recommendations or Wrapped), then:

    soundtrack/overnight.sh --until 07:30

Use `--limit 5` for a quick test, or `--audible` to hear it. Scores are recalibrated against your whole
library as it fills in (`.venv-audio/bin/python -m soundtrack.audio recalibrate`).
