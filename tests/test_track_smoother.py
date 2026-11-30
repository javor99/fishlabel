import math

import pytest

from app.domain.models import TrackedBox
from app.services.track_smoother import TrackSmoother


def box(f, cx=500.0, cy=300.0, w=100.0, h=60.0, **kw):
    return TrackedBox(f, cx - w / 2, cy - h / 2, w, h, **kw)


def area(b):
    return b.w * b.h


def max_step(out):
    """Largest frame-to-frame change of area (as a ratio >= 1)."""
    return max(max(area(c) / area(p), area(p) / area(c)) for p, c in zip(out, out[1:]))


def run(raw, fps=30.0):
    return list(TrackSmoother(fps).smooth(raw))


def test_first_box_is_kept_exactly_and_flags_survive():
    """The first box passes through unchanged, and flags such as score and end survive.
    How: Smooths two boxes and compares the first box's numbers and the second box's end flag.
    """
    out = run([box(0, score=.9), box(1, end=True)])
    assert (out[0].x, out[0].y, out[0].w, out[0].h, out[0].score) == (450, 270, 100, 60, .9) and out[1].end is True


def test_steady_motion_is_followed_with_hardly_any_lag():
    """A smoothly moving object is tracked closely, so the smoother adds no visible delay.
    How: Moves a box 2 px per frame for 60 frames. The output centre must stay within 6 px of the input and the area must never change more than 2% per frame.
    """
    raw = [box(i, cx=500 + 2 * i) for i in range(60)]
    out = run(raw)
    assert max(abs((o.x + o.w / 2) - (r.x + r.w / 2)) for o, r in zip(out, raw)) < 6        # a few pixels at most
    assert max_step(out) < 1.02


def test_a_one_frame_5x_spike_is_ignored():
    """A single frame where the outline becomes 5x too tall is filtered out.
    How: Replaces frame 15 of a steady track with a box 5x taller and checks that the output height stays near 60 around it.
    """
    raw = [box(i) for i in range(30)]
    raw[15] = box(15, w=100, h=300, cy=450)                                                    # outline suddenly 5x taller
    out = run(raw)
    assert max_step(out) < 1.05 and abs(out[15].h - 60) < 3 and abs(out[16].h - 60) < 3


def test_repeated_spikes_and_a_ten_frame_glitch_never_leak_through():
    """Several spikes and one 10-frame burst of garbage never reach the output.
    How: Injects 5 huge boxes plus 10 consecutive garbage frames into an 80-frame track and checks every output box stays near 100x60 with no sudden jumps.
    """
    raw = [box(i) for i in range(80)]
    for f in (10, 12, 14, 30, 31):
        raw[f] = box(f, w=450, h=900, cy=600)
    for f in range(50, 60):                                                                    # 10 frames (0.33 s) of garbage
        raw[f] = box(f, w=800, h=580)
    out = run(raw)
    assert max_step(out) < 1.05 and all(abs(o.w - 100) < 8 and abs(o.h - 60) < 6 for o in out)


def test_a_real_size_change_is_followed_but_gradually():
    """A real change of size (the animal gets closer) is accepted, but gradually.
    How: The box doubles in size at frame 20 and stays. The output must never jump by more than 12% per frame, must reach about 200x120 and must still be below 140 wide at frame 25.
    """
    raw = [box(i) for i in range(20)] + [box(i, w=200, h=120) for i in range(20, 120)]       # animal really doubles in size
    out = run(raw)
    assert max_step(out) < 1.12                                                                # never a sudden step...
    assert abs(out[-1].w - 200) < 10 and abs(out[-1].h - 120) < 6                              # ...yet it gets there
    assert out[25].w < 140                                                                     # slowly, not instantly


def test_jitter_is_reduced():
    """Random shaking of the box size is reduced.
    How: Adds seeded random noise to a steady track and checks that the output's width has a clearly lower standard deviation than the input.
    """
    import random
    rnd = random.Random(1)
    raw = [box(i, cx=500 + rnd.uniform(-4, 4), w=100 + rnd.uniform(-5, 5), h=60 + rnd.uniform(-3, 3)) for i in range(100)]
    out = run(raw)
    sd = lambda xs: math.sqrt(sum((x - sum(xs) / len(xs)) ** 2 for x in xs) / len(xs))        # noqa: E731
    assert sd([o.w for o in out]) < 0.7 * sd([r.w for r in raw])


def test_frame_gaps_are_allowed_proportionally_more_change():
    """When frames are missing, a larger change is allowed because more time has passed.
    How: Skips from frame 1 to frame 5 with a 10% larger box and checks it is accepted.
    """
    out = run([box(0), box(1), box(5, cx=520, w=110, h=66)])                                  # object missing for 3 frames, then back
    assert abs(out[2].w - 110) < 8                                                             # accepted: it is a plausible change over 4 frames


def test_persistently_wrong_boxes_cannot_take_over_instantly():
    """If the tracker is wrong for a long time (merged with the background), the output still changes slowly.
    How: After 10 normal frames, feeds 70 frames of a huge box and checks no step above 12% and a still-small width 20 frames later.
    """
    raw = [box(i) for i in range(10)] + [box(i, w=900, h=700) for i in range(10, 80)]          # SAM merged with the background for good
    out = run(raw)
    assert max_step(out) < 1.12 and out[10 + 20].w < 400                                      # still small 20 frames later
