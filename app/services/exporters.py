"""Concrete export strategies. Each is independent and implements the Exporter port."""
import csv
import io
import json
import zipfile
from collections import defaultdict
from pathlib import Path

from ..domain.models import ExportContext, ExportResult
from ..domain.ports import Exporter, VideoProcessor


class CsvExporter(Exporter):
    key = "csv"

    def export(self, ctx: ExportContext) -> ExportResult:
        v, out = ctx.video, io.StringIO()
        w = csv.writer(out)
        w.writerow(["video", "frame", "time_s", "track_id", "label", "x", "y", "w", "h", "note", "auto_generated"])
        for b in ctx.boxes:
            w.writerow([v.name, b.frame, round(b.frame / v.fps, 3), b.track, b.label,
                        round(b.x, 1), round(b.y, 1), round(b.w, 1), round(b.h, 1), b.note or "", int(bool(b.auto))])
        return ExportResult(out.getvalue().encode(), "text/csv", f"{ctx.safe_name}.csv")


class CocoExporter(Exporter):
    key = "coco"

    def export(self, ctx: ExportContext) -> ExportResult:
        v = ctx.video
        images = [{"id": f, "file_name": f"{ctx.safe_name}_{f:06d}.jpg", "width": v.width, "height": v.height,
                   "frame_index": f, "time_s": f / v.fps} for f in sorted({b.frame for b in ctx.boxes})]
        anns = [{"id": i + 1, "image_id": b.frame, "category_id": ctx.labels.index(b.label) + 1,
                 "bbox": [b.x, b.y, b.w, b.h], "area": b.w * b.h, "iscrowd": 0, "track_id": b.track, "auto_generated": bool(b.auto)}
                for i, b in enumerate(ctx.boxes)]
        doc = {"images": images, "annotations": anns,
               "categories": [{"id": i + 1, "name": n} for i, n in enumerate(ctx.labels)]}
        return ExportResult(json.dumps(doc).encode(), "application/json", f"{ctx.safe_name}.coco.json")


class YoloExporter(Exporter):
    key = "yolo"

    def export(self, ctx: ExportContext) -> ExportResult:
        v, by_frame = ctx.video, defaultdict(list)
        for b in ctx.boxes:
            by_frame[b.frame].append(b)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("classes.txt", "\n".join(ctx.labels) + "\n")
            for f, boxes in by_frame.items():
                lines = [f"{ctx.labels.index(b.label)} {(b.x + b.w / 2) / v.width:.6f} {(b.y + b.h / 2) / v.height:.6f} "
                         f"{b.w / v.width:.6f} {b.h / v.height:.6f}" for b in boxes]
                z.writestr(f"labels/{ctx.safe_name}_{f:06d}.txt", "\n".join(lines) + "\n")
        return ExportResult(buf.getvalue(), "application/zip", f"{ctx.safe_name}.yolo.zip")


class FramesExporter(Exporter):
    key = "frames"

    def __init__(self, processor: VideoProcessor):
        self.processor = processor

    def export(self, ctx: ExportContext) -> ExportResult:
        v, buf = ctx.video, io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
            for f in sorted({b.frame for b in ctx.boxes}):
                jpeg = self.processor.extract_frame_jpeg(Path(ctx.video_path), (f + 0.5) / v.fps)
                if jpeg:
                    z.writestr(f"images/{ctx.safe_name}_{f:06d}.jpg", jpeg)
        return ExportResult(buf.getvalue(), "application/zip", f"{ctx.safe_name}.frames.zip")
