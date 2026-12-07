"""Regression tests from scenarios.json (the user's feedback during design).

Run from the reader folder:  python3 -m unittest discover -s soundtrack/tests -t .
"""
import copy
import json
import re
import tempfile
import unittest
from pathlib import Path

from soundtrack import feedback, matcher, scenes, store, tagging

HERE = Path(__file__).resolve().parent
SCEN = json.loads((HERE / "scenarios.json").read_text(encoding="utf-8"))
FIX = json.loads((HERE / "fixtures.json").read_text(encoding="utf-8"))
CFG = matcher.load_config()
ID = {k: v["id"] for k, v in SCEN["tracks"].items()}


def tracks(**swap):
    out = []
    for t in copy.deepcopy(FIX["tracks"]):
        if t["key"] in swap:
            t.update(swap[t["key"]])
        out.append(t)
    return out


def cues(book):
    out = []
    for c in copy.deepcopy(FIX["cues"][book]):
        c["book_id"] = book
        out.append(c)
    return out


def run(book, settings=None, trs=None):
    cs = cues(book)
    res = matcher.match_book(cs, trs or tracks(), CFG, settings or {}, pins=FIX["pins"])
    by_case = {c["case"]: (c, res[matcher.cue_key(c)]) for c in cs}
    return cs, res, by_case


def history_before(cs, res, cue):
    h = {}
    for c in sorted(cs, key=matcher.cue_sort_key):
        if matcher.cue_sort_key(c) >= matcher.cue_sort_key(cue):
            break
        p = res[matcher.cue_key(c)]["pick"]
        if p:
            h[p] = c["chapter"]
    return h


def score_at(cs, res, cue, track_id, settings=None, trs=None):
    t = next(t for t in (trs or tracks()) if t["spotify_id"] == track_id)
    return matcher.score(cue, t, {"cfg": CFG, "settings": settings or {}, "history": history_before(cs, res, cue)})


class Scenarios(unittest.TestCase):
    """One test per case in scenarios.json, checked against its assert block."""

    def test_every_scenario_has_a_fixture(self):
        have = {c["case"] for b in FIX["cues"].values() for c in b}
        for case in SCEN["cases"]:
            self.assertIn(case["id"], have, case["id"])

    def check(self, case_id, settings=None):
        case = next(c for c in SCEN["cases"] if c["id"] == case_id)
        book = "orv" if case_id.startswith("orv") else "solo-leveling"
        cs, res, by = run(book, settings)
        cue, r = by[case_id]
        a = case["assert"]
        for k in a.get("not_picked", []):
            self.assertNotEqual(r["pick"], ID[k], f"{case_id}: {k} must not be picked")
        if "picked" in a:
            self.assertEqual(r["pick"], ID[a["picked"]], f"{case_id}: expected {a['picked']}, got {r}")
        if "via" in a:
            self.assertEqual(r["via"], a["via"])
        for k in a.get("allowed", []):
            s = score_at(cs, res, cue, ID[k], settings)
            self.assertGreaterEqual(s["total"], CFG["min_score"], f"{case_id}: {k} should clear min_score: {s}")
            self.assertEqual(s["lyrics"], 0.0, f"{case_id}: lyrics check must not block {k}")
            self.assertNotIn(ID[k], r["held_back"])
        for k in a.get("baggage_applied", []):
            self.assertEqual(score_at(cs, res, cue, ID[k], settings)["baggage"], CFG["modifiers"]["story_baggage"])
        for k in a.get("boss_bump_applied", []):
            self.assertEqual(score_at(cs, res, cue, ID[k], settings)["boss"], CFG["modifiers"]["boss_bump_brawl"])
        for k in a.get("repeat_penalty_applied", []):
            self.assertLess(score_at(cs, res, cue, ID[k], settings)["repeat"], 0.0)
        if "combat" in a:
            self.assertEqual(cue["combat"], a["combat"])
        if "combat_not" in a:
            self.assertNotEqual(cue["combat"], a["combat_not"])
        if "scene_resolved_max" in a:
            self.assertLessEqual(cue["axes"]["resolved"], a["scene_resolved_max"])
        if "scene_swagger_min" in a:
            self.assertGreaterEqual(cue["axes"]["swagger"], a["scene_swagger_min"])
        if "scene_goofy_max" in a:
            self.assertLessEqual(cue["axes"]["goofy"], a["scene_goofy_max"])
        return cs, res, cue, r

    def test_sl_system_window(self):
        cs, res, cue, r = self.check("sl-system-window")
        # LEveL is rejected on the merits (resolved song over an open scene), not just because it is reserved
        self.assertLess(score_at(cs, res, cue, ID["level"])["total"], CFG["min_score"])
        self.assertEqual(r["pick"], ID["stranger_things"])

    def test_sl_jeju_arrival(self):
        _, _, _, r = self.check("sl-jeju-arrival")
        self.assertEqual(r["via"], "reserved")

    def test_sl_jeju_king_fight(self):
        _, _, _, r = self.check("sl-jeju-king-fight")
        self.assertIn(ID["dark_aria"], r["held_back"])
        self.assertIsNotNone(r["pick"])

    def test_sl_jeju_extraction(self):
        self.check("sl-jeju-extraction")

    def test_sl_hospital(self):
        _, _, _, r = self.check("sl-hospital")
        self.assertEqual(r["pick"], ID["like_a_tattoo"])

    def test_sl_thomas_brawl(self):
        self.check("sl-thomas-brawl")

    def test_sl_thomas_dominance(self):
        self.check("sl-thomas-dominance")

    def test_orv_dokja_trolling(self):
        cs, res, cue, r = self.check("orv-dokja-trolling", {"commentary_mode": True})
        self.assertEqual(score_at(cs, res, cue, ID["stole_ya_flow"])["boss"], 0.0)
        self.assertEqual(r["pick"], ID["stole_ya_flow"], "commentary mode allows STOLE YA FLOW")
        cs, res, cue, r = self.check("orv-dokja-trolling", {"commentary_mode": False})
        s = score_at(cs, res, cue, ID["stole_ya_flow"], {"commentary_mode": False})
        self.assertEqual(s["out_of_world"], CFG["modifiers"]["out_of_world"])
        self.assertNotEqual(r["pick"], ID["stole_ya_flow"], "in-world mode must not pick rap here")

    def test_orv_gigantomachia(self):
        self.check("orv-gigantomachia")

    def test_repeat_adagio(self):
        cs, res, by = run("solo-leveling")
        self.assertEqual(by["jeju-fallen"][1]["pick"], ID["adagio"], "fixture premise: adagio plays at Jeju")
        self.check("repeat-adagio")


class Rules(unittest.TestCase):
    def test_guessed_cannot_beat_evidence(self):
        """Origin: That's It and Kuroi Light guessed as menacing from their names."""
        g = FIX["guessed_variants"]
        trs = tracks(thats_it=g["thats_it"], kuroi_light=g["kuroi_light"]) + [dict(g["evidence_menace"])]
        cs, res, by = run("solo-leveling", trs=trs)
        cue, r = by["sl-thomas-dominance"]
        top_guess = score_at(cs, res, cue, ID["thats_it"], trs=trs)["total"]
        self.assertGreater(top_guess, r["score"], "premise: the guess looks better on paper")
        self.assertNotIn(r["pick"], (ID["thats_it"], ID["kuroi_light"]))
        self.assertEqual(r["via"], "score")

    def test_guessed_may_win_only_when_no_evidence_clears(self):
        g = FIX["guessed_variants"]
        cue = cues("solo-leveling")[-1]
        guess = dict(tracks()[0], spotify_id="g1", in_library=False, **{k: v for k, v in g["thats_it"].items()})
        weak = dict(tracks()[0], spotify_id="w1", axes={"intensity": 0, "darkness": 0, "resolved": 10, "swagger": 0, "goofy": 10})
        r = matcher.pick_for_cue(cue, [guess, weak], {"cfg": CFG, "settings": {}, "history": {}})
        self.assertEqual((r["pick"], r["via"]), ("g1", "guessed"))

    def test_keep_current_when_nothing_clears(self):
        cs = cues("solo-leveling")
        cue = next(c for c in cs if c["case"] == "sl-thomas-dominance")
        chill = [t for t in tracks() if t["key"] in ("thats_it", "kuroi_light", "like_a_tattoo")]
        r = matcher.pick_for_cue(cue, chill, {"cfg": CFG, "settings": {}, "history": {}})
        self.assertIsNone(r["pick"])

    def test_lyrics_check_is_narrow(self):
        cs, res, by = run("solo-leveling")
        cue, r = by["sl-funeral-lyrics"]
        self.assertLess(score_at(cs, res, cue, "test-party-anthem")["lyrics"], 0)
        self.assertNotEqual(r["pick"], "test-party-anthem")

    def test_resolved_mismatch_hurts_more_than_others(self):
        scene = {"intensity": 5, "darkness": 5, "resolved": 2, "swagger": 5, "goofy": 5}
        over = dict(scene, resolved=8)
        other = dict(scene, darkness=11)  # same raw gap on a normal axis
        self.assertLess(matcher.base_score(scene, over, CFG), matcher.base_score(scene, other, CFG) - 1)

    def test_bonuses_stack(self):
        cue = dict(cues("solo-leveling")[0], combat="brawl", peak=False)
        egg = next(t for t in tracks() if t["key"] == "eggman")
        s = matcher.score(cue, egg, {"cfg": CFG, "settings": {}, "history": {}})
        self.assertAlmostEqual(s["library"] + s["boss"], 0.8)

    def test_peak_library_bonus_is_smaller(self):
        cue = dict(cues("solo-leveling")[0], peak=True)
        s = matcher.score(cue, tracks()[0], {"cfg": CFG, "settings": {}, "history": {}})
        self.assertEqual(s["library"], CFG["modifiers"]["library_bonus_peak"])

    def test_boss_theme_exempt_from_baggage_unless_learned(self):
        cue = dict(cues("solo-leveling")[0])
        egg = next(t for t in tracks() if t["key"] == "eggman")
        ctx = {"cfg": CFG, "settings": {}, "history": {}}
        self.assertEqual(matcher.score(cue, egg, ctx)["baggage"], 0.0)
        self.assertEqual(matcher.score(cue, dict(egg, baggage_learned=True), ctx)["baggage"], CFG["modifiers"]["story_baggage"])

    def test_baggage_waived_for_same_book(self):
        cue = dict(cues("solo-leveling")[0])
        story = dict(tracks()[0], function="story", source_work="Solo Leveling")
        self.assertEqual(matcher.score(cue, story, {"cfg": CFG, "settings": {}, "history": {}})["baggage"], 0.0)

    def test_repeat_penalty_fades(self):
        h = {"x": 100}
        self.assertEqual(matcher.repeat_penalty("x", 100, h, CFG), CFG["modifiers"]["repeat_penalty_start"])
        self.assertEqual(matcher.repeat_penalty("x", 100 + CFG["modifiers"]["repeat_penalty_fade_chapters"], h, CFG), 0.0)

    def test_no_hardcoded_weights(self):
        src = (Path(matcher.__file__)).read_text(encoding="utf-8")
        for v in ("0.5", "0.15", "0.25", "0.3", "1.5", "2.0", "7.5"):
            self.assertNotRegex(src, r"(?<![\w.])" + re.escape(v) + r"(?![\d])", f"literal {v} in matcher.py")


class NoHindsight(unittest.TestCase):
    """The mood call must never see text past the cue."""

    def test_mood_context_stops_at_cue(self):
        chs = [{"title": "A", "p": ["a0", "a1", "a2"]}, {"title": "B", "p": ["b0", "b1", "WINDOW", "LATER-TRIUMPH"]}]
        ctx = scenes.mood_context(chs, 1, 2, 2)
        self.assertIn("WINDOW", ctx)
        self.assertNotIn("LATER-TRIUMPH", ctx)
        self.assertIn("a2", ctx)
        prompt = scenes.mood_prompt(ctx)
        self.assertNotIn("LATER-TRIUMPH", prompt)

    def test_cue_finder_never_returns_mood(self):
        p = scenes.cues_prompt({"title": "B", "p": ["x"]}, 3)
        self.assertNotIn('"now"', p)
        self.assertNotIn('"axes"', p)


class Tagging(unittest.TestCase):
    def test_crowd_tags_map_to_axes(self):
        r = tagging.axes_from_lastfm([{"name": "chill", "count": 100}, {"name": "mellow", "count": 60}])
        self.assertIsNotNone(r)
        self.assertLess(r["axes"]["intensity"], 4)

    def test_thin_crowd_data_gives_nothing(self):
        self.assertIsNone(tagging.axes_from_lastfm([{"name": "seen live", "count": 100}, {"name": "chill", "count": 3}]))

    def test_combine_never_reads_title(self):
        t = {"spotify_id": "x", "name": "Menacing Dark Evil Doom", "artists": ["Death"], "album": "Horror"}
        out = tagging.combine(t, {})
        self.assertNotIn("axes", out, "no evidence means no mood tags, whatever the title says")

    def test_user_correction_wins(self):
        t = {"spotify_id": "x", "axes": {a: 8 for a in CFG["axes"]}, "confidence": "guessed"}
        t = feedback.apply_tag_correction(t, {"intensity": 2, "darkness": 3}, CFG)
        self.assertEqual(matcher.effective_confidence(t), "user")
        self.assertEqual(matcher.effective_axes(t, CFG)["intensity"], 2)


class FeedbackFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        store.set_root(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_skips_teach_baggage(self):
        store.save_tracks({"b": {"spotify_id": "b", "function": "battle"}})
        for i in range(CFG["baggage_skip_threshold"]):
            feedback.record({"type": "skip", "spotify_id": "b", "cue_anchor": f"orv:1:p{i}"}, CFG)
        self.assertTrue(store.load_tracks()["b"]["baggage_learned"])

    def test_pin_is_stored(self):
        feedback.record({"type": "pin", "spotify_id": "z", "cue_anchor": "orv:5:p0"}, CFG)
        self.assertEqual(store.pins()["orv:5:p0"], "z")

    def test_wrong_vibe_scene_moves_axis(self):
        store.save_cues("orv", 5, [{"book_id": "orv", "chapter": 5, "anchor": "p0", "axes": {"intensity": 5}}])
        feedback.record({"type": "wrong_vibe", "spotify_id": "z", "cue_anchor": "orv:5:p0", "axis": "intensity",
                         "target": "scene", "direction": "too_low"}, CFG)
        self.assertGreater(store.load_cues("orv", 5)[0]["axes"]["intensity"], 5)


if __name__ == "__main__":
    unittest.main()
