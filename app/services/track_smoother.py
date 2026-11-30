"""Motion filter for tracker output: boxes change gradually and naturally, never in sudden jumps.

SAM's masks occasionally latch onto a much larger region for a frame or a few (measured on real footage: outline
456x156 -> 448x959 and back, area x6..x280, 34 times in 281 frames). A fish or lobster cannot do that in 1/30 s.
The filter:
  1. rejects physically impossible jumps (size or position) and HOLDS the last good box for a short while,
  2. limits how fast the size and position may change afterwards (slew-rate limit), and
  3. low-pass filters the remaining jitter.
Pure and tracker-agnostic: works on any stream of TrackedBox.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Iterable, Iterator

from ..domain.models import TrackedBox


@dataclass(frozen=True)
class SmoothingConfig:
    # a raw box is an "outlier" if, compared with the current smoothed box, it changes by more than this in ONE frame
    max_area_ratio: float = 1.8          # area grows/shrinks more than x1.8
    max_side_ratio: float = 1.6          # either side grows/shrinks more than x1.6
    max_jump_body: float = 0.9           # centre moves more than 0.9 body lengths
    hold_seconds: float = 0.7            # keep the last good box this long while raw boxes stay implausible
    # once accepted, how fast the smoothed box may move (per second -> scaled by fps)
    max_size_factor_per_s: float = 2.5   # size can change x2.5 per second at most
    max_move_body_per_s: float = 6.0     # centre can move 6 body lengths per second at most
    size_alpha: float = 0.45             # low-pass weights (1 = follow raw exactly)
    move_alpha: float = 0.7


class TrackSmoother:
    def __init__(self, fps: float, config: SmoothingConfig | None = None):
        self.cfg, self.fps = config or SmoothingConfig(), max(1.0, fps)
        self.hold_max = max(2, round(self.cfg.hold_seconds * self.fps))
        self._s: tuple[float, float, float, float] | None = None    # smoothed centre x, y, width, height
        self._frame: int | None = None
        self._held = 0
        self._following = False                                       # hold expired: follow the new reality, gradually
        self.held_frames = 0                                          # statistics (how many frames were corrected)

    # ------------------------------------------------------------------ public
    def smooth(self, boxes: Iterable[TrackedBox]) -> Iterator[TrackedBox]:
        for b in boxes:
            yield self.update(b)

    def update(self, raw: TrackedBox) -> TrackedBox:
        r = (raw.x + raw.w / 2, raw.y + raw.h / 2, max(raw.w, 1.0), max(raw.h, 1.0))
        if self._s is None:                                           # the first box (from the click) is kept exactly
            self._s, self._frame = r, raw.frame
            return raw
        gap = max(1, raw.frame - (self._frame or raw.frame))
        self._frame = raw.frame
        implausible = self._implausible(r, gap)
        if implausible and not self._following and self._held < self.hold_max:
            self._held += 1
            self.held_frames += 1                                     # glitch: hold the last good box
        else:
            # a glitch that outlives the hold is treated as real: follow it, but only at the slew-limited pace,
            # until the raw boxes are plausible again
            self._following = implausible
            self._held = 0
            self._s = self._step(r, gap)
        cx, cy, w, h = self._s
        return replace(raw, x=cx - w / 2, y=cy - h / 2, w=w, h=h)

    # ------------------------------------------------------------------ internals
    def _implausible(self, r, gap: int) -> bool:
        cx, cy, w, h = self._s
        rw, rh = r[2] / w, r[3] / h
        area, side = rw * rh, max(rw, rh, 1 / rw, 1 / rh)
        jump = math.hypot(r[0] - cx, r[1] - cy) / max(w, h)
        c = self.cfg
        return (area > c.max_area_ratio ** gap or area < c.max_area_ratio ** -gap
                or side > c.max_side_ratio ** gap or jump > c.max_jump_body * gap)

    def _step(self, r, gap: int):
        cx, cy, w, h = self._s
        c = self.cfg
        max_log = math.log(c.max_size_factor_per_s) / self.fps * gap          # size: gradual, slew-limited
        lw = _clamp(c.size_alpha * math.log(r[2] / w), max_log)
        lh = _clamp(c.size_alpha * math.log(r[3] / h), max_log)
        nw, nh = w * math.exp(lw), h * math.exp(lh)
        max_move = c.max_move_body_per_s / self.fps * gap * max(w, h)           # position: gradual, slew-limited
        return (cx + _clamp(c.move_alpha * (r[0] - cx), max_move),
                cy + _clamp(c.move_alpha * (r[1] - cy), max_move), nw, nh)


def _clamp(v: float, limit: float) -> float:
    return max(-limit, min(limit, v))
