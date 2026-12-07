"""Run a fixed-size YOLO26 NCNN segmentation export without PyTorch on the Pi."""

from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np
import yaml

from .predictions import TARGET_NAME, Prediction


_MASK_CHANNELS = 32
_MASK_STRIDE = 4
# Match the predict defaults in the project's pinned Ultralytics 8.4.230.
_NMS_IOU = 0.50
_MAX_DETECTIONS = 1_000


def _letterbox_span(height: int, width: int, size: int) -> tuple[int, int, int, int]:
    scale = size / max(height, width)
    scaled_h = max(round(height * scale), 1)
    scaled_w = max(round(width * scale), 1)
    top = round((size - scaled_h) / 2 - 0.1)
    left = round((size - scaled_w) / 2 - 0.1)
    return top, left, scaled_h, scaled_w


def _extract(extractor, name: str) -> np.ndarray:
    status, output = extractor.extract(name)
    if status:
        raise RuntimeError(f"NCNN could not read the model output {name} (status {status}).")
    return np.array(output, dtype=np.float32)


class PiSegmenter:
    """Reusable NCNN network for individual frames from either camera."""

    def __init__(self, model_dir: str | Path, *, threads: int = 4, class_id: int | None = None):
        if type(threads) is not int or threads < 1:
            raise ValueError("NCNN thread count must be a positive integer.")
        try:
            import ncnn
        except ImportError as exc:
            raise RuntimeError("Install the ncnn Python package to run the Pi backend.") from exc

        directory = Path(model_dir).expanduser().resolve()
        metadata = yaml.safe_load((directory / "metadata.yaml").read_text(encoding="utf-8"))
        if (
            not isinstance(metadata, dict)
            or metadata.get("head") != "Segment26"
            or metadata.get("task") != "segment"
            or metadata.get("batch") != 1
        ):
            raise ValueError("Use a batch-one YOLO26 instance segmentation export.")
        size = metadata.get("imgsz")
        if (
            not isinstance(size, list) or len(size) != 2 or type(size[0]) is not int
            or size[0] != size[1] or size[0] < 32 or size[0] % 32
        ):
            raise ValueError("Use an NCNN export with a fixed square input size divisible by 32.")
        names = metadata.get("names", {})
        if isinstance(names, list):
            names = dict(enumerate(names))
        if not isinstance(names, dict) or set(names) != set(range(len(names))):
            raise ValueError("The segmentation export is missing its class names.")
        if class_id is None:
            if names != {0: TARGET_NAME}:
                raise ValueError(f"Expected one class named {TARGET_NAME}.")
            class_id = 0
        elif type(class_id) is not int or class_id not in names:
            raise ValueError("The requested diagnostic class ID is absent from the model.")

        self.imgsz = size[0]
        self._class_id = class_id
        self._classes = len(names)
        self._end_to_end = bool(metadata.get("end2end") or metadata.get("args", {}).get("nms"))
        self._ncnn = ncnn
        self._network = ncnn.Net()
        self._network.opt.num_threads = threads
        self._network.opt.use_vulkan_compute = False
        for name, load in (
            ("model.ncnn.param", self._network.load_param),
            ("model.ncnn.bin", self._network.load_model),
        ):
            path = directory / name
            if not path.is_file():
                raise FileNotFoundError(f"Missing NCNN model file: {path}")
            if load(str(path)):
                raise ValueError(f"NCNN could not load {path}.")

        inputs = self._network.input_names()
        outputs = sorted(self._network.output_names())
        if len(inputs) != 1 or len(outputs) != 2:
            raise ValueError("Expected one input and two outputs from the NCNN segmentation export.")
        self._input = inputs[0]
        self._detections, self._prototypes = outputs

    def _boxes(self, raw: np.ndarray, confidence: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        floor = np.float32(confidence)
        if float(floor) < confidence:
            floor = np.nextafter(floor, np.float32(np.inf))
        # Some exporters preserve end-to-end predictions. Ultralytics's NCNN
        # export normally switches to anchor predictions with unfused NMS.
        if self._end_to_end:
            if raw.ndim != 2 or raw.shape[1] != 6 + _MASK_CHANNELS:
                raise RuntimeError(f"Unexpected end-to-end detection shape: {raw.shape}.")
            retained = raw[(raw[:, 4] >= floor) & (raw[:, 5] == self._class_id)][:_MAX_DETECTIONS]
            return retained[:, :4], retained[:, 4], retained[:, 6:]

        mask_start = 4 + self._classes
        if raw.ndim != 2 or raw.shape[0] != mask_start + _MASK_CHANNELS:
            raise RuntimeError(f"Unexpected anchor detection shape: {raw.shape}.")
        rows = raw.T
        rows = rows[rows[:, 4 + self._class_id] >= floor]
        if self._classes > 1:
            rows = rows[rows[:, 4:mask_start].argmax(axis=1) == self._class_id]

        scores = rows[:, 4 + self._class_id]
        xywh = rows[:, :4].copy()
        xywh[:, :2] -= xywh[:, 2:] / 2
        # Scores already passed the caller's threshold. NMSBoxes expects xywh
        # with the origin at the upper-left corner, not at the box center.
        ids = cv2.dnn.NMSBoxes(xywh.tolist(), scores.tolist(), 0, _NMS_IOU)
        ids = np.asarray(ids, dtype=np.intp).reshape(-1)[:_MAX_DETECTIONS]
        boxes = rows[ids, :4]
        half = boxes[:, 2:] / 2
        boxes[:, 2:] = boxes[:, :2] + half
        boxes[:, :2] -= half
        return boxes, scores[ids], rows[ids, mask_start:]

    def predict(self, frame_bgr: np.ndarray, *, confidence: float) -> list[Prediction]:
        if not math.isfinite(confidence) or not 0 < confidence <= 1:
            raise ValueError("Confidence must be greater than zero and at most one.")
        if (
            not isinstance(frame_bgr, np.ndarray) or frame_bgr.dtype != np.uint8
            or frame_bgr.ndim != 3 or frame_bgr.shape[2] != 3 or not frame_bgr.size
        ):
            raise ValueError("Expected a nonempty uint8 BGR camera frame.")

        height, width = frame_bgr.shape[:2]
        top, left, scaled_h, scaled_w = _letterbox_span(height, width, self.imgsz)
        resized = cv2.resize(frame_bgr, (scaled_w, scaled_h), interpolation=cv2.INTER_LINEAR)
        padded = cv2.copyMakeBorder(
            resized, top, self.imgsz - scaled_h - top, left, self.imgsz - scaled_w - left,
            cv2.BORDER_CONSTANT, value=(114, 114, 114),
        )
        blob = cv2.dnn.blobFromImage(padded, 1 / 255, swapRB=True)[0]

        with self._network.create_extractor() as extractor:
            status = extractor.input(self._input, self._ncnn.Mat(blob))
            if status:
                raise RuntimeError(f"NCNN rejected the input frame (status {status}).")
            boxes, scores, weights = self._boxes(_extract(extractor, self._detections), confidence)
            if not len(boxes):
                return []
            prototypes = _extract(extractor, self._prototypes)

        mask_size = self.imgsz // _MASK_STRIDE
        if prototypes.shape != (_MASK_CHANNELS, mask_size, mask_size):
            raise RuntimeError(f"Unexpected mask prototype shape: {prototypes.shape}.")
        boxes[:, [0, 2]] = (boxes[:, [0, 2]] - left) / (scaled_w / width)
        boxes[:, [1, 3]] = (boxes[:, [1, 3]] - top) / (scaled_h / height)
        boxes = np.clip(np.ceil(boxes), 0, [width, height, width, height]).astype(np.intp)
        logits = (weights @ prototypes.reshape(_MASK_CHANNELS, -1)).reshape(-1, mask_size, mask_size)

        # Upsample only as far as needed to crop the letterbox on full pixels.
        pad = (self.imgsz - scaled_h) | (self.imgsz - scaled_w)
        factor = _MASK_STRIDE // math.gcd(_MASK_STRIDE, pad | (pad // 2))
        enlarged = factor * mask_size
        mask_top, mask_left, mask_h, mask_w = _letterbox_span(height, width, enlarged)
        predictions = []
        for (x1, y1, x2, y2), score, values in zip(boxes, scores, logits):
            if x1 >= x2 or y1 >= y2:
                continue
            if factor != 1:
                values = cv2.resize(values, (enlarged, enlarged), interpolation=cv2.INTER_LINEAR)
            content = values[mask_top : mask_top + mask_h, mask_left : mask_left + mask_w]
            full = cv2.resize(content, (width, height), interpolation=cv2.INTER_LINEAR)
            foreground = full[y1:y2, x1:x2] > 0
            if foreground.any():
                mask = np.zeros((height, width), dtype=bool)
                mask[y1:y2, x1:x2] = foreground
                predictions.append(Prediction(float(score), mask))
        return predictions
