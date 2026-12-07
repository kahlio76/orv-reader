# Tagging pipeline

Goal: accurate track tags from sound and real listener data. Never from a title.

## Track tags

Same axes as scenes: intensity, darkness, resolved, swagger, goofy (0 to 10). Plus:

- `function`: `battle`, `story`, or `other` (soundtrack tracks only; drives boss bump and baggage)
- `has_vocals`, `lyric_theme` (short, for the narrow contradiction check)
- `sources`: which evidence produced the tags, and a `confidence` of `user`, `heard`, `crowd`, or `guessed`

## Sources, highest trust first

1. **User corrections.** Final word.
2. **Audio analysis ("heard").** Essentia (mood, arousal/valence, aggressiveness) and CLAP (score audio directly against text prompts like "smug swagger" or "eerie, unresolved"). Runs on captured audio.
3. **Last.fm crowd tags.** `track.getTopTags` takes artist + track name, needs only an API key, returns listener tags ordered by count. Strong on mainstream songs, thin on obscure OST tracks.
4. **Soundtrack context via web search.** For game/anime OST tracks, find where the track is used (boss battle, ending, cutscene). This sets `function`. Weak for general mood, very good for function.
5. **AcousticBrainz dump, low weight.** Frozen as of 2022, matches only ~50% of tracks by name, and the project shut down partly over data quality. Tiebreaker only.

The LLM combines whatever evidence exists into tags and records which sources were used.

## Run order

1. Pull the full saved library via the Spotify API (paginate).
2. Batch Last.fm + OST web lookups. Minutes, not hours.
3. Build a priority queue for audio analysis: songs with no evidence first, then songs where sources disagree, then everything else.
4. Overnight capture runs (below).

## Overnight capture runs

- 1,600 songs at full length is ~93 hours. Instead, use the playback API to seek to ~3 points per song (intro, middle, ~70% where boss tracks usually peak) and capture ~20 seconds at each. About 1 minute per song, ~27 hours total, 3 to 4 nights.
- Capture Spotify's audio on macOS with ScreenCaptureKit. Should work with the volume down; test first.
- Run `caffeinate` so the Mac doesn't sleep.
- Turn on a Spotify **private session** first, or the run trashes recommendations and Wrapped.
- **Never write audio to disk.** Extract features in memory, store numbers and tags only.

## Ongoing

Any song played normally afterwards gets analyzed in the background and upgraded to `heard`.
