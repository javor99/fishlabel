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
    text = CsvExporter().export(ctx()).content.decode()
    assert "clip,3,0.12,1,Shark,20.0,10.0,100.0,50.0," in text


def test_coco_category_ids_follow_label_order():
    doc = json.loads(CocoExporter().export(ctx()).content)
    assert doc["annotations"][0]["category_id"] == 2 and doc["images"][0]["frame_index"] == 3


def test_yolo_normalised_centre_format():
    z = zipfile.ZipFile(io.BytesIO(YoloExporter().export(ctx()).content))
    assert z.read("labels/clip_000003.txt").decode().split() == ["1", "0.350000", "0.350000", "0.500000", "0.500000"]
