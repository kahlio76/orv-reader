# Reader Soundtrack: instructions for Claude Code

This folder is a design spec, not an implementation. Build the feature it describes.

## What this is

A soundtrack layer for an ebook reader. While the user reads (first target: Omniscient Reader's Viewpoint as an epub, in their custom ORV reader app), the system shows a floating song card at the right moments and plays a fitting track through Spotify. Picks come mostly from their own Spotify library (~1,600 songs), with outside songs allowed when they're clearly better.

## Read in this order

1. `SPEC.md`: the full design and every rule. Source of truth.
2. `config/scoring.json`: all weights and thresholds. Never hardcode these.
3. `docs/tagging-pipeline.md`: how songs get tagged (accurately, from sound).
4. `schemas/`: data shapes for track tags, scene cues, and feedback.
5. `tests/scenarios.json`: regression cases built from the user's own feedback. These must pass.

## Before writing code

- Check whether the ORV reader app already exists in the working tree and what stack it uses. Integrate with it rather than starting a parallel app. If it doesn't exist, ask before choosing a stack.
- Spotify API restrictions apply to new apps (see SPEC.md, "Platform constraints"). Do not design around Audio Features, Audio Analysis, Recommendations, or 30s previews.

## Non-negotiables

- Never tag a song's mood from its title, artist, or album name. Sound and real listener data only. Metadata is used only for baggage and track-function checks.
- Mood at a cue is judged from the text up to that point only. Lookahead never sets the mood label.
- Never store captured audio. Store extracted features and tags only.
- Every weight lives in `config/scoring.json` so it can be tuned.

## Style for any UI

Black and white monochrome, terminal look, monospace. Black base, white ink, some gray.
