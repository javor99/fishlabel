from __future__ import annotations

import base64
import json
import re

import httpx

from ..domain.errors import UpstreamError
from ..domain.models import Description
from ..domain.ports import ObjectDescriber

INSTRUCTION = (
    "This is a frame from a video (often underwater, but it can be anything). The user clicked the object marked "
    "by the red square, at x={px:.0f}%, y={py:.0f}% of the image. Identify that single physical object (an animal, plant, "
    "rock, equipment...). IGNORE on-screen text, timestamps, camera labels, watermarks and overlays: they are never the "
    "answer; if the click is on one, pick the physical object right next to it. Look at ALL the other creatures in the "
    "frame too: the answer must be the one at the click, and its names must tell it apart from the others (an octopus among "
    "fish is \"octopus\", not \"fish\"). "
    "Reply with ONLY compact JSON: {{\"names\": [...], \"box\": [x, y, w, h], \"others\": [...]}}. "
    "\"names\": up to 3 lowercase names, most specific first, then simpler or broader wording an open-vocabulary "
    "detector may recognise better (e.g. [\"orange clownfish\", \"clownfish\", \"fish\"]; for a camouflaged animal "
    "also include a plain word like \"crab\"). \"box\": a tight box around the WHOLE object (not around the red "
    "square), as fractions 0-1 of the image width/height: x,y = top-left corner, w,h = size. "
    "\"others\": up to 4 lowercase names of OTHER kinds of creature or object visible nearby (may be empty)."
)

SAME_INSTRUCTION = (
    "Image 1 is a tight crop of one specific creature that is being tracked through a video. Image 2 is a crop from a later "
    "moment of the tracking. Is image 2 the SAME kind of creature as image 1 (same species and body shape, e.g. an octopus is "
    "not a fish)? The pose, size and lighting may differ; be lenient about those, strict about the kind of animal. "
    "Reply with ONLY compact JSON: {\"same\": true} or {\"same\": false}."
)


def clean_phrase(text: str, max_len: int = 60) -> str:
    """Model output -> safe short text prompt (first line, no quotes/punctuation, bounded length)."""
    line = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    line = re.sub(r"[\"'`*_#.:;!?()\[\]{}<>]", " ", line)
    return re.sub(r"\s+", " ", line).strip().lower()[:max_len].strip()


def clean_phrases(text: str, limit: int = 3) -> list[str]:
    """'a | b\nc' -> up to `limit` unique cleaned phrases."""
    out: list[str] = []
    for part in re.split(r"[|\n]", text or ""):
        p = clean_phrase(part)
        if p and p not in out:
            out.append(p)
    return out[:limit]


def parse_description(text: str) -> Description:
    """Model reply -> names + optional box. Accepts JSON (optionally fenced) or the older 'a | b | c' text."""
    raw = (text or "").strip()
    m = re.search(r"\{.*\}", raw, re.S)
    if m:
        try:
            data = json.loads(m.group(0))
            names = clean_phrases("\n".join(str(n) for n in (data.get("names") or [])))
            return Description(names, _valid_box(data.get("box")))
        except (ValueError, AttributeError, TypeError):
            pass
    return Description(clean_phrases(raw))


def _valid_box(box) -> tuple | None:
    try:
        x, y, w, h = (float(v) for v in box)
    except (TypeError, ValueError):
        return None
    if not (0 <= x < 1 and 0 <= y < 1 and 0.01 <= w <= 1 and 0.01 <= h <= 1):
        return None
    return (x, y, min(w, 1 - x), min(h, 1 - y))


class NullDescriber(ObjectDescriber):
    available = False

    def status(self) -> dict:
        return {"enabled": False, "model": None}

    def describe(self, *a, **k) -> Description:
        raise UpstreamError("AI naming is not configured")


class OpenAIObjectDescriber(ObjectDescriber):
    """Asks an OpenAI vision model (default gpt-6-astra, Responses API) to name the clicked object.
    The frame (with the click marked) leaves this machine, so it is only active when a key is configured."""
    available = True

    def __init__(self, api_key: str, model: str = "gpt-6-astra", client_factory=httpx.Client):
        self.model = model
        self._client = lambda: client_factory(base_url="https://api.openai.com", timeout=45.0,
                                              headers={"Authorization": f"Bearer {api_key}"})

    def status(self) -> dict:
        return {"enabled": True, "model": self.model}

    def same_creature(self, crop_a: bytes, crop_b: bytes) -> bool | None:
        img = lambda b: {"type": "input_image", "image_url": "data:image/jpeg;base64," + base64.b64encode(b).decode()}  # noqa: E731
        body = {"model": self.model, "max_output_tokens": 600, "input": [{"role": "user", "content": [
            {"type": "input_text", "text": SAME_INSTRUCTION}, img(crop_a), img(crop_b)]}]}
        try:
            with self._client() as c:
                r = c.post("/v1/responses", json=body)
            if r.status_code != 200:
                return None
            text = "\n".join(c.get("text", "") for o in r.json().get("output", []) if o.get("type") == "message"
                             for c in o.get("content", []) if c.get("type") == "output_text")
            m = re.search(r"\{.*\}", text, re.S)
            same = json.loads(m.group(0)).get("same") if m else None
            return same if isinstance(same, bool) else None
        except (httpx.HTTPError, ValueError, AttributeError, TypeError):
            return None

    def describe(self, image_jpeg: bytes, x: float, y: float, width: int, height: int) -> Description:
        body = {"model": self.model, "max_output_tokens": 300, "input": [{"role": "user", "content": [
            {"type": "input_text", "text": INSTRUCTION.format(px=100 * x / width, py=100 * y / height)},
            {"type": "input_image", "image_url": "data:image/jpeg;base64," + base64.b64encode(image_jpeg).decode()}]}]}
        try:
            with self._client() as c:
                r = c.post("/v1/responses", json=body)
        except httpx.HTTPError as e:
            raise UpstreamError(f"could not reach OpenAI: {type(e).__name__}") from e
        if r.status_code != 200:
            try:
                msg = r.json()["error"]["message"]
            except Exception:  # noqa: BLE001
                msg = r.text[:120]
            raise UpstreamError(f"OpenAI {r.status_code}: {msg[:160]}")
        parts = [c.get("text", "") for o in r.json().get("output", []) if o.get("type") == "message"
                 for c in o.get("content", []) if c.get("type") == "output_text"]
        desc = parse_description("\n".join(parts))
        if not desc.names:
            raise UpstreamError("the model returned no object name")
        return desc
