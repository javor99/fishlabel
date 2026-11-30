import io
import json
import zipfile

from app.domain.models import Box, ExportContext, Video, VideoStatus
from app.services.exporters import CocoExporter, CsvExporter, YoloExporter


def ctx():
    v = Video(id="a", name="clip", status=VideoStatus.READY, fps=25, width=200, height=100, frames=50)
    boxes = [Box(frame=3, track=1, label="Shark", x=20, y=10, w=100, h=50)]
    return ExportContext(v, boxes, ["Fish", "Shark"], "/x.mp4", "clip")


def test_csv():
    """The CSV export has one row per box with the video name, frame, seconds, track, label and box numbers.
    How: Exports a one-box video and looks for the exact expected row text (frame 3 at 25 fps is 0.12 s).
    """
    text = CsvExporter().export(ctx()).content.decode()
    assert "clip,3,0.12,1,Shark,20.0,10.0,100.0,50.0," in text


def test_coco_category_ids_follow_label_order():
    """In COCO output the category id is the label's 1-based position in the species list.
    How: Exports with the labels ['Fish', 'Shark'] and checks that a Shark box gets category_id 2 and the image entry has frame_index 3.
    """
    doc = json.loads(CocoExporter().export(ctx()).content)
    assert doc["annotations"][0]["category_id"] == 2 and doc["images"][0]["frame_index"] == 3


def test_yolo_normalised_centre_format():
    """YOLO files hold class index, then centre x/y and width/height as fractions of the frame.
    How: Exports a 200x100 video, opens the zip in memory and compares the label file for frame 3 with the expected normalised numbers.
    """
    z = zipfile.ZipFile(io.BytesIO(YoloExporter().export(ctx()).content))
    assert z.read("labels/clip_000003.txt").decode().split() == ["1", "0.350000", "0.350000", "0.500000", "0.500000"]
