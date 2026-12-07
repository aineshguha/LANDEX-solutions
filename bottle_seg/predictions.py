"""Load the trained single-class model and return masks at camera resolution."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np


TARGET_NAME = "plastic_water_bottle"
DEFAULT_IMAGE_SIZE = 640
DEFAULT_NCNN_THREADS = 4
RUNTIMES = ("ultralytics", "direct-ncnn")


@dataclass(frozen=True)
class Prediction:
    confidence: float
    mask: np.ndarray


def load_model(path: str | Path, *, backend: str = "ultralytics", threads: int = DEFAULT_NCNN_THREADS):
    path = Path(path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"Trained segmentation model was not found: {path}")
    if backend == "direct-ncnn":
        from .pi_backend import PiSegmenter

        return PiSegmenter(path, threads=threads)

    from ultralytics import YOLO

    if (path.is_file() and path.suffix.lower() in {".pt", ".onnx"}) or (
        path.is_dir() and path.name.endswith("_ncnn_model")
    ):
        model = YOLO(str(path))
    else:
        raise ValueError("Use a trained .pt checkpoint, .onnx file, or _ncnn_model directory.")
    if model.task != "segment" or model.names != {0: TARGET_NAME}:
        raise ValueError(f"Expected a segmentation model with one class named {TARGET_NAME}.")
    return model


def predict_masks(
    model,
    image_path: str | Path | np.ndarray,
    *,
    confidence: float,
    imgsz: int = DEFAULT_IMAGE_SIZE,
    device: str | None = None,
    backend: str = "ultralytics",
) -> tuple[np.ndarray, list[Prediction]]:
    """Return the original BGR image and a Boolean mask for each prediction."""
    if backend == "direct-ncnn":
        import cv2

        if model.imgsz != imgsz:
            raise ValueError(f"Requested {imgsz}px. Match the export size of {model.imgsz}px.")
        frame = image_path if isinstance(image_path, np.ndarray) else cv2.imread(str(image_path))
        if frame is None:
            raise ValueError(f"Could not read image: {image_path}")
        return frame, model.predict(frame, confidence=confidence)

    source = str(image_path) if isinstance(image_path, Path) else image_path
    # Ultralytics uses a strict comparison on native scores. Round the inference
    # floor down so a score at the requested threshold survives postprocessing.
    inference_floor = float(np.nextafter(np.float32(confidence), np.float32(-np.inf)))
    results = model.predict(
        source=source,
        conf=max(0.0, inference_floor),
        imgsz=imgsz,
        device=device,
        classes=[0],
        retina_masks=True,
        rect=False,
        verbose=False,
    )
    used_size = tuple(model.predictor.imgsz)
    if used_size != (imgsz, imgsz):
        width, height = used_size[1], used_size[0]
        raise ValueError(f"Requested {imgsz}px but the model used {width} × {height}px. Match the export size.")
    if not results:
        raise ValueError("No image was decoded.")
    result = results[0]
    if result.boxes is None or len(result.boxes) == 0:
        return result.orig_img, []
    if result.masks is None:
        raise ValueError("The model returned boxes without instance masks.")

    scores = result.boxes.conf.cpu().numpy()
    masks = result.masks.data.cpu().numpy().astype(bool, copy=False)
    if len(masks) != len(scores) or masks.shape[1:] != result.orig_img.shape[:2]:
        raise ValueError("The model did not return one original-size mask per detection.")
    return result.orig_img, [
        Prediction(float(score), mask)
        for score, mask in zip(scores, masks)
        if float(score) >= confidence
    ]


def model_digest(path: str | Path) -> str:
    path = Path(path).expanduser().resolve()
    digest = hashlib.sha256()
    if path.is_file():
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    elif path.is_dir():
        files = sorted(child for child in path.rglob("*") if child.is_file())
        for child in files:
            digest.update(child.relative_to(path).as_posix().encode("utf-8") + b"\0")
            digest.update(bytes.fromhex(model_digest(child)))
    else:
        raise FileNotFoundError(f"Trained segmentation model was not found: {path}")
    return digest.hexdigest()


def read_calibration(
    path: str | Path,
    model_path: str | Path,
    *,
    backend: str = "ultralytics",
    threads: int = DEFAULT_NCNN_THREADS,
) -> tuple[float, int]:
    """Load a successful validation result for this exact model artifact."""
    report = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(report, dict) or report.get("split") != "val":
        raise ValueError("Expected a calibration report from the validation split.")
    confidence = report.get("selected_confidence")
    if confidence is None:
        raise ValueError("Calibration abstained. There is no approved confidence threshold.")
    imgsz = report.get("imgsz")
    if (
        not isinstance(confidence, (int, float))
        or isinstance(confidence, bool)
        or not math.isfinite(confidence)
        or not 0 < confidence < 1
        or type(imgsz) is not int
        or imgsz < 32
        or imgsz % 32
    ):
        raise ValueError("Calibration report has an invalid confidence or image size.")
    if report.get("model_sha256") != model_digest(model_path):
        raise ValueError("Calibration belongs to a different checkpoint or export. Recalibrate this model.")
    if report.get("backend", "ultralytics") != backend or (
        backend == "direct-ncnn" and report.get("threads") != threads
    ):
        raise ValueError("Use the same runtime and NCNN thread count that produced the calibration report.")
    return float(confidence), imgsz
