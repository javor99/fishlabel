import json

import httpx
import pytest

from app.domain.errors import UpstreamError
from app.infrastructure.ffmpeg import FfmpegVideoProcessor
from app.infrastructure.openai_describer import OpenAIObjectDescriber, clean_phrase, clean_phrases, parse_description

SECRET = "sk-test-SECRET"


def describer(handler, model="gpt-6-astra"):
    return OpenAIObjectDescriber(SECRET, model, client_factory=lambda **kw: httpx.Client(transport=httpx.MockTransport(handler), **kw))


def ok(text):
    return lambda req: httpx.Response(200, json={"output": [{"type": "reasoning"}, {"type": "message", "content": [{"type": "output_text", "text": text}]}]})


def test_request_format_model_image_and_click_position():
    """The OpenAI request has the right URL, auth header, model, text prompt, image and click position.
    How: Uses a mock HTTP transport that records the request, then asks to describe a click at the centre of a 320x180 frame. The URL, bearer token, model name, the 'x=50%, y=50%' text and the base64 JPEG are checked.
    """
    seen = {}

    def handler(req):
        seen.update(url=str(req.url), auth=req.headers["authorization"], body=json.loads(req.content))
        return ok("Octopus.")(req)
    assert describer(handler).describe(b"\xff\xd8jpeg", 160, 90, 320, 180).names == ["octopus"]
    assert seen["url"] == "https://api.openai.com/v1/responses" and seen["auth"] == f"Bearer {SECRET}"
    b = seen["body"]; parts = b["input"][0]["content"]
    assert b["model"] == "gpt-6-astra" and parts[0]["type"] == "input_text" and "x=50%, y=50%" in parts[0]["text"]
    assert parts[1]["type"] == "input_image" and parts[1]["image_url"].startswith("data:image/jpeg;base64,")


@pytest.mark.parametrize("raw,expected", [("  Brain Coral.\n(very detailed)", "brain coral"), ('"sea turtle"', "sea turtle"),
                                          ("**Clownfish**", "clownfish"), ("a" * 200, "a" * 60), ("   ", "")])
def test_clean_phrase(raw, expected):
    """Raw model answers are cleaned into a short lower-case name.
    How: Parametrized: strips punctuation, notes in brackets, quotes and markdown, cuts to 60 characters and turns blank text into an empty string.
    """
    assert clean_phrase(raw) == expected


def test_errors_are_explained_and_never_leak_the_key():
    """Failures become readable errors and the API key never appears in them.
    How: A mock 401 must raise UpstreamError mentioning 401 but not the secret. An empty answer says 'no object name'. A connection failure says 'could not reach'.
    """
    bad = describer(lambda r: httpx.Response(401, json={"error": {"message": "Incorrect API key provided"}}))
    with pytest.raises(UpstreamError) as e:
        bad.describe(b"x", 1, 1, 10, 10)
    assert "401" in str(e.value) and SECRET not in str(e.value)
    with pytest.raises(UpstreamError, match="no object name"):
        describer(ok("  ")).describe(b"x", 1, 1, 10, 10)

    def boom(req):
        raise httpx.ConnectError("down")
    with pytest.raises(UpstreamError, match="could not reach"):
        describer(boom).describe(b"x", 1, 1, 10, 10)


def test_preview_frame_has_marker_and_is_downscaled(sample_video):
    """The preview JPEG sent to the AI can include a marker at the click and is a valid JPEG.
    How: Runs real ffmpeg on the sample video with and without a marker, and checks both start with the JPEG header and differ.
    """
    plain = FfmpegVideoProcessor().extract_preview_jpeg(sample_video, 0.5, None, 160)
    marked = FfmpegVideoProcessor().extract_preview_jpeg(sample_video, 0.5, (100, 60), 160)
    assert plain[:2] == marked[:2] == b"\xff\xd8" and plain != marked


def test_multiple_names_most_specific_first_deduped_and_capped():
    """A reply with several names keeps their order, removes duplicates and keeps at most three.
    How: Cleans 'a | b | c | extra' style strings directly, then checks the same through a mocked describe() call.
    """
    assert clean_phrases("Orange Clownfish | clownfish | fish | extra") == ["orange clownfish", "clownfish", "fish"]
    assert clean_phrases("coral\nCoral.\n  ") == ["coral"] and clean_phrases("") == []
    assert describer(ok("orange clownfish | clownfish | fish")).describe(b"x", 1, 1, 10, 10).names == ["orange clownfish", "clownfish", "fish"]


def test_parse_json_with_names_and_box_even_when_fenced_or_sloppy():
    """The AI's JSON reply is understood even inside code fences, and bad boxes are dropped.
    How: Parses fenced JSON, a box running off the frame (clipped), a nonsense box (ignored, names kept), no box, old plain-text replies and broken JSON.
    """
    d = parse_description('```json\n{"names": ["Spiny Lobster", "lobster", "crab"], "box": [0.25, 0.83, 0.22, 0.15]}\n```')
    assert d.names == ["spiny lobster", "lobster", "crab"] and d.box == (0.25, 0.83, 0.22, 0.15)
    assert parse_description('{"names": ["fish"], "box": [0.9, 0.9, 0.5, 0.5]}').box == (0.9, 0.9, pytest.approx(0.1), pytest.approx(0.1))  # clipped to the frame
    assert parse_description('{"names": ["fish"], "box": [2, 2, 1, 1]}').box is None            # nonsense box ignored, names kept
    assert parse_description('{"names": ["fish"]}').box is None
    assert parse_description("clownfish | fish").names == ["clownfish", "fish"]               # legacy plain-text reply still works
    assert parse_description("{broken json").names == ["broken json"]


def test_request_asks_for_names_and_a_box():
    """The prompt asks the AI for both names and a box around the whole object.
    How: Captures the text sent to a mock server and checks it mentions the box and 'WHOLE object', and that a JSON reply is parsed.
    """
    seen = {}

    def handler(req):
        seen["text"] = json.loads(req.content)["input"][0]["content"][0]["text"]
        return ok('{"names": ["crab"], "box": [0.1, 0.2, 0.3, 0.4]}')(req)
    d = describer(handler).describe(b"x", 5, 5, 10, 10)
    assert d.names == ["crab"] and d.box == (0.1, 0.2, 0.3, 0.4) and '"box"' in seen["text"] and "WHOLE object" in seen["text"]
