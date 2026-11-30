"""Turn raw "this crop looks like the reference" hits into scenes with an on-screen duration. Pure logic.

Everything user-facing is time ("12 s on screen"), never frame counts."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Scene:
    start: float                  # seconds
    end: float
    score: float                  # best similarity in the scene (0..1)
    mean_score: float
    hits: int                     # how many sampled moments matched
    best: dict                    # the best candidate: {"t", "box", "score", "thumb"}
    is_reference: bool = False    # overlaps the track the search started from
    moments: list = None          # every matching sampled moment: {"t", "box", "score"} (no thumbnails)

    @property
    def duration(self) -> float:
        return round(self.end - self.start, 3)

    def to_dict(self) -> dict:
        return {"start": round(self.start, 2), "end": round(self.end, 2), "duration": self.duration,
                "score": round(self.score, 3), "mean_score": round(self.mean_score, 3), "hits": self.hits,
                "best": self.best, "is_reference": self.is_reference, "moments": self.moments or []}


def build_scenes(candidates: list[dict], threshold: float, interval_s: float, video_duration: float,
                 reference_range: tuple[float, float] | None = None) -> list[Scene]:
    """Group matching moments (score >= threshold) into scenes. Moments closer than ~2.5 sampling steps belong to the
    same scene, so one missed sample does not split it. A scene spans half a step before its first hit to half a step
    after its last."""
    hits = sorted((c for c in candidates if c["score"] >= threshold), key=lambda c: c["t"])
    groups: list[list[dict]] = []
    for c in hits:
        if groups and c["t"] - groups[-1][-1]["t"] <= 2.5 * interval_s:
            groups[-1].append(c)
        else:
            groups.append([c])
    scenes = []
    for g in groups:
        start, end = max(0.0, g[0]["t"] - interval_s / 2), min(video_duration, g[-1]["t"] + interval_s / 2)
        best = max(g, key=lambda c: c["score"])
        scene = Scene(start, end, best["score"], sum(c["score"] for c in g) / len(g), len(g), best,
                      moments=[{"t": c["t"], "box": c["box"], "score": c["score"]} for c in g])
        if reference_range:
            overlap = max(0.0, min(end, reference_range[1]) - max(start, reference_range[0]))
            scene.is_reference = overlap >= 0.5 * max(1e-6, end - start)
        scenes.append(scene)
    return scenes


def total_screen_time(scenes: list[Scene], include_reference: bool = False) -> float:
    return round(sum(s.duration for s in scenes if include_reference or not s.is_reference), 2)


def auto_threshold(candidates: list[dict], interval_s: float, video_duration: float, reference_range=None,
                   max_scenes: int = 12, floor: float = 0.0) -> float:
    """Lowest threshold that still gives at most `max_scenes` scenes: used when the calibration is not confident,
    so the user sees the best guesses instead of nothing (and can still move the slider)."""
    scores = sorted({round(c["score"], 4) for c in candidates if c["score"] >= floor})
    for th in scores:
        shown = [s for s in build_scenes(candidates, th, interval_s, video_duration, reference_range) if not s.is_reference]
        if len(shown) <= max_scenes:
            return th
    return scores[-1] if scores else floor
