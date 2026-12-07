# Reader Soundtrack: spec

## 1. The idea

Inspired by TikTok edits that put a manga chapter over a perfectly chosen song (example: "No One Noticed" over chapter 47 of a manga). The music lands because an editor chose it and timed it. This system does the editor's job for a book: it reads ahead, finds the moments that matter, and picks music for them from the reader's own library.

## 2. Architecture

1. **Precache pass.** Before reading (or chapter by chapter ahead of the reader), an LLM reads the book and produces a list of cues (see `schemas/scene_cue.schema.json`).
2. **Track tagging.** Every song in the library gets tags from real evidence (see `docs/tagging-pipeline.md`).
3. **Matcher.** For each cue, scores every candidate track and picks one, applying the rules in section 5.
4. **Reader UI.** As the reader reaches a cue, shows a floating card and starts playback through the Spotify Web API (user has Premium).

## 3. Cues

A cue is created at:

- every chapter start, and
- any mid-chapter point where the mood shifts hard.

Each cue also gets:

- `peak`: true for the big moments (reveals, arrivals, climaxes). Peak cues are where reserved tracks get spent.
- `spoiler_sensitive`: true if knowing the song early would spoil the scene.

## 4. Scene tagging (the most important rule)

**Mood is judged only from the text up to the cue, from the reader's point of view at that moment. No hindsight.**

The lookahead pass may only set:

- `trajectory`: where things are heading ("escalating", "a turn is coming"), used to pick music that builds toward it.
- track reservations (section 5.6).

Origin of this rule: in Solo Leveling's double dungeon, the System window appearing was tagged "ascension" using hindsight, and the triumphant song LEveL got picked. In the moment, the reader's reaction is "what the hell is this", not "I'm a god". The correct pick is eerie and unresolved.

### Scene axes (0 to 10)

| Axis | Meaning |
|---|---|
| intensity | how charged the moment is |
| darkness | how grim or threatening |
| resolved | does the moment feel settled (high) or open, uncertain (low) |
| swagger | cocky confidence, someone winning and enjoying it |
| goofy | slapstick, cartoonish absurdity |

`swagger` and `goofy` are separate on purpose. Dokja trolling a constellation is swagger, not goofy.

### Combat type

One of `brawl`, `massacre`, `tactical`, `none`.

- **brawl**: even, physical, back-and-forth fight. Boss music shines.
- **massacre**: one side getting slaughtered. Horror, not a boss fight.
- **tactical**: a fight about outthinking the other side. Tension music.

## 5. Matcher

### 5.1 Base score

Base match = similarity between scene axes and track axes, scaled to 0 to 10. Exact formula is up to the implementation (weighted distance is fine), but `resolved` mismatches must hurt a lot: a resolved song over an unresolved scene is the classic failure.

### 5.2 Modifiers (values in `config/scoring.json`)

| Modifier | Default | Rule |
|---|---|---|
| library bonus | +0.5 | track is in the user's saved library |
| library bonus at peaks | +0.15 | replaces the above at peak cues; the best song should win there |
| recent-play bonus | +0.25 | heavily played recently but not saved |
| boss bump | +0.3 | track function is `battle` AND combat type is `brawl` |
| story baggage | -1.5 | track function is `story` (ending themes, character themes, cutscene music) |
| out-of-world | -2.0 | only when "in-world" mode is on (see 5.7) and the track clearly sits outside the book's world (e.g. rap over a fantasy fight) |
| repeat penalty | starts -1.0 | same track used earlier in the same book; fades to 0 over ~50 chapters |
| guessed tags | see 5.4 | |

Bonuses stack: a library boss track in a brawl gets +0.8.

### 5.3 Baggage details

- Applies only to `story` function tracks. **Boss and battle themes are exempt**, because their association is to a kind of moment (a fight), which transfers.
- Exception: a boss theme against a character the user was attached to behaves like a story track. Learn these from skips.
- Waive the penalty if the track's source relates to the current book.

### 5.4 Tag confidence

Each track's tags carry a confidence level from their sources (see the tagging pipeline). Rules:

- A track with only `guessed` tags can never beat a track with `heard` or `crowd` tags. It may only win a cue if nothing with real evidence clears the minimum score.
- Guessed tags are fine for narrowing the candidate list.

Origin: "That's It" (Yung Lean, Future, Metro Boomin) and "Kuroi Light" (Death Note OST) were guessed as menacing from their names. Both are actually chill. They were wrongly picked for a "cold dominance" scene with confident-looking scores.

### 5.5 Minimum score

If no candidate clears `min_score`, do not force a pick. Keep the current track playing (or show no card). A confident wrong card is worse than no card.

### 5.6 Reserved tracks

The lookahead pass allocates the best-fitting tracks to peak cues, and those tracks are held back from earlier cues. Example from Solo Leveling:

- LEveL is rejected at the System window (unresolved scene) and saved.
- It finally plays when Jinwoo appears at Cha Hae-in's feet on Jeju Island, when the triumph is earned.
- DARK ARIA is held back during the Ant King fight so it lands on the extraction ("Arise").

### 5.7 In-world vs commentary mode (user setting)

- **Commentary on**: music can comment from outside the book's world. "STOLE YA FLOW" over a swagger standoff is allowed.
- **In-world**: out-of-world penalty applies.

### 5.8 Lyrics check (narrow)

Only catch blatant contradictions, like a party anthem landing on a funeral because its beat scored as melancholic. Matching is on how a song feels, not what it says. Example of a fine pick: Sade's "Like a Tattoo" (a love song) over Jinwoo visiting his mom in the hospital. The user explicitly approved this.

### 5.9 Outside-library candidates

Spotify can't be scored exhaustively. For each cue, the LLM proposes outside candidates, they're looked up on Spotify, tagged by the same pipeline (initially at low confidence unless Last.fm data exists), and scored alongside the library.

## 6. Reader UI

- Floating card at each cue: `now:` mood label, `next:` trajectory, and a play control.
- **Spoiler safety**: the card shows only the mood tag until tapped. For `spoiler_sensitive` cues, hold the card until the reader passes the beat.
- Playback via Spotify Web API on the user's active device (Premium). Card can also just link the track.
- Boss tracks loop well, which suits fight scenes where reading speed varies wildly.

## 7. Feedback

- **Wrong vibe** button on a card, with which axis was off. Adjusts the track's tags or the scene's.
- **Tag correction** from the card ("this is chill, not menacing"). Overrides everything for that track.
- **Pins**: the user can pin a song to a specific cue. Pins also serve as few-shot examples of the user's matching taste for the LLM. Known pin: Gigantomachia (ORV) -> "Prajnaparamitopadesa to Quell Seven Calamities" (HOYO-MiX).
- Skips teach baggage (which OST tracks are welded to specific moments for this user).

## 8. Platform constraints

- Spotify restricted Audio Features, Audio Analysis, Recommendations, Related Artists, Featured Playlists, and 30-second previews for apps created after 2024-11-27. Treat them as unavailable.
- Still available: saved library, recently played, track/album metadata, artist genres, playback control (Premium).

## 9. Open questions

- Exact base-score formula and axis weights.
- How fast the repeat penalty should fade (user hinted DARK ARIA felt over-penalized at the Thomas Andre fight).
- Crossfade behavior between cues.
- Whether to sync the cue precache between Mac and iPhone (the reader syncs progress across both).
