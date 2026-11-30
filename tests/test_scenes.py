import pytest

from app.services.scenes import build_scenes, total_screen_time


def c(t, score, thumb=None):
    return {"t": t, "box": [1, 2, 3, 4], "score": score, "thumb": thumb}


def test_nearby_hits_merge_into_one_scene_with_a_duration_in_seconds():
    """Matches that are close in time merge into one scene whose length is in seconds.
    How: Feeds hits at 10, 12, 14 and 40 s (2 s sampling). Expects one scene 9-15 s with 3 hits and a separate scene at 39-41 s. The best hit, top score and mean score of the first scene are checked.
    """
    sc = build_scenes([c(10, .8), c(12, .9), c(14, .7), c(40, .75)], threshold=.6, interval_s=2, video_duration=100)
    assert [(s.start, s.end, s.duration, s.hits) for s in sc] == [(9, 15, 6, 3), (39, 41, 2, 1)]
    assert sc[0].best["t"] == 12 and sc[0].score == .9 and sc[0].mean_score == pytest.approx(.8)


def test_one_missed_sample_does_not_split_a_scene_but_a_real_gap_does():
    """One missed sample inside a scene does not break it, but a longer gap does.
    How: Hits 4 s apart must give 1 scene; hits 6 s apart must give 2.
    """
    assert len(build_scenes([c(10, .8), c(14, .8)], .6, 2, 100)) == 1          # a sample missing in between (4 s apart)
    assert len(build_scenes([c(10, .8), c(16, .8)], .6, 2, 100)) == 2          # 6 s apart: different scenes


def test_threshold_is_the_sensitivity_slider_and_scenes_are_clamped_to_the_video():
    """The threshold works as the sensitivity slider, and scenes never extend past the video ends.
    How: Builds scenes at 0.6, 0.8 and 0.95 from the same candidates. Scene edges are clamped to 0 and 100 s, a higher threshold drops weak hits, and a very high one returns nothing.
    """
    cands = [c(0, .65), c(1, .9), c(99.5, .7)]
    assert [(s.start, s.end) for s in build_scenes(cands, .6, 2, 100)] == [(0, 2), (98.5, 100)]
    assert len(build_scenes(cands, .8, 2, 100)) == 1 and build_scenes(cands, .95, 2, 100) == []


def test_the_reference_track_is_flagged_and_excluded_from_the_screen_time_total():
    """The scene made by the reference track is marked, and left out of the screen-time total by default.
    How: Passes a reference_range of 4-8 s. The first scene must be flagged is_reference. total_screen_time must be 4 s without it and 7 s with include_reference=True.
    """
    sc = build_scenes([c(5, .9), c(6, .9), c(30, .8), c(32, .8)], .6, 2, 100, reference_range=(4, 8))
    assert [s.is_reference for s in sc] == [True, False]
    assert total_screen_time(sc) == 4 and total_screen_time(sc, include_reference=True) == 7


def test_no_candidates_no_scenes():
    """No candidates give no scenes and zero screen time.
    How: Calls the builder with an empty list.
    """
    assert build_scenes([], .5, 2, 10) == [] and total_screen_time([]) == 0


def test_auto_threshold_shows_the_best_guesses_when_calibration_is_unsure():
    """When calibration is unsure, the automatic threshold still shows a useful number of best guesses.
    How: Creates 30 well separated moments with rising scores. A limit of 5 must give exactly 5 scenes. A limit of 100 returns everything (lowest score as threshold) and no candidates returns the floor.
    """
    from app.services.scenes import auto_threshold
    cands = [c(5 + 10 * i, .5 + .02 * i) for i in range(30)]            # 30 well separated moments, scores .50 .. 1.08
    th = auto_threshold(cands, 2.0, 400, max_scenes=5)
    assert len(build_scenes(cands, th, 2.0, 400)) == 5                   # the 5 best, not zero and not all 30
    assert auto_threshold(cands, 2.0, 400, max_scenes=100) == .5         # few enough anyway -> everything
    assert auto_threshold([], 2.0, 10, floor=.3) == .3
