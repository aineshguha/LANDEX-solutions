"""Measure instance-mask errors and select a precision-first confidence threshold."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .predictions import (
    DEFAULT_IMAGE_SIZE,
    DEFAULT_NCNN_THREADS,
    Prediction,
    RUNTIMES,
    load_model,
    model_digest,
    predict_masks,
    read_calibration,
)


MASK_IOU = 0.50
DEFAULT_THRESHOLDS = (0.05, 0.10, 0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.85, 0.90, 0.95, 0.98)
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}


@dataclass
class ScoredImage:
    path: str
    tags: tuple[str, ...]
    instances: int
    predictions: list[tuple[float, float | None]]


def dataset_root(data: Path) -> Path:
    if data.is_dir():
        return data
    if data.is_file() and data.suffix.lower() in {".yaml", ".yml"}:
        return data.parent
    raise ValueError(f"Expected a prepared dataset directory or its data.yaml: {data}")


def load_manifest(root: Path, split: str) -> dict[str, dict]:
    path = root / "manifest.jsonl"
    if not path.is_file():
        return {}
    entries = (json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
    return {entry["image"]: entry for entry in entries if entry["split"] == split}


def read_masks(path: Path, shape: tuple[int, int]) -> list[np.ndarray]:
    """Require a label file even for negative images, where it is empty."""
    if not path.is_file():
        raise ValueError(f"Missing label {path}. Use an empty file for a verified negative.")
    height, width = shape
    masks = []
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        parts = line.split()
        if not parts:
            continue
        if parts[0] != "0" or len(parts) < 7 or len(parts) % 2 != 1:
            raise ValueError(f"{path}:{number} must contain class 0 and at least three polygon vertices.")
        try:
            vertices = np.asarray(parts[1:], dtype=np.float64).reshape(-1, 2)
        except ValueError as exc:
            raise ValueError(f"{path}:{number} contains invalid normalized coordinates.") from exc
        if not np.isfinite(vertices).all() or (vertices < 0).any() or (vertices > 1).any():
            raise ValueError(f"{path}:{number} contains invalid normalized coordinates.")
        if cv2.contourArea(vertices.astype(np.float32)) <= 0:
            raise ValueError(f"{path}:{number} contains a collapsed mask polygon.")
        pixels = np.rint(vertices * [width, height]).astype(np.int32)
        pixels = np.minimum(pixels, [width - 1, height - 1]).astype(np.int32, copy=False)
        mask = np.zeros((height, width), dtype=np.uint8)
        cv2.fillPoly(mask, [pixels], 1)
        masks.append(mask.astype(bool))
    return masks


def match_predictions(
    predictions: list[Prediction],
    truth_masks: list[np.ndarray],
) -> list[tuple[float, float | None]]:
    # Match largest-confidence detections first. Each labeled bottle can be
    # matched once. Every confidence cutoff is a prefix of this same ordering.
    unmatched = {index: (mask, np.count_nonzero(mask)) for index, mask in enumerate(truth_masks)}
    matches = []
    for prediction in sorted(predictions, key=lambda item: item.confidence, reverse=True):
        best_id = None
        best_iou = 0.0
        mask_area = np.count_nonzero(prediction.mask) if unmatched else 0
        for target_id, (target, target_area) in unmatched.items():
            intersection = np.count_nonzero(prediction.mask & target)
            if intersection == 0:
                continue
            union = mask_area + target_area - intersection
            iou = intersection / union
            if iou > best_iou:
                best_id, best_iou = target_id, iou
        if best_id is not None and best_iou >= MASK_IOU:
            del unmatched[best_id]
            matches.append((prediction.confidence, best_iou))
        else:
            matches.append((prediction.confidence, None))
    return matches


def score_split(
    root: Path,
    split: str,
    manifest: dict[str, dict],
    model,
    *,
    floor: float,
    imgsz: int,
    device: str | None,
    backend: str,
) -> list[ScoredImage]:
    image_dir = root / "images" / split
    label_dir = root / "labels" / split
    images = sorted(
        path for path in image_dir.rglob("*") if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS
    )
    if not images:
        raise ValueError(f"No images found in {image_dir}. Prepare the {split} split first.")

    scored = []
    for image_path in images:
        label_path = label_dir / image_path.relative_to(image_dir).with_suffix(".txt")
        if not label_path.is_file():
            raise ValueError(f"Missing label {label_path}. Use an empty file for a verified negative.")
        try:
            image, predictions = predict_masks(
                model, image_path, confidence=floor, imgsz=imgsz, device=device, backend=backend
            )
        except (IndexError, OSError, ValueError) as exc:
            raise ValueError(f"Prediction failed for {image_path}: {exc}") from exc
        truth = read_masks(label_path, image.shape[:2])
        relative = image_path.relative_to(root).as_posix()
        tags = manifest.get(relative, {}).get("tags", [])
        tags = tuple(sorted({tag for tag in tags if isinstance(tag, str)})) if isinstance(tags, list) else ()
        scored.append(ScoredImage(relative, tags, len(truth), match_predictions(predictions, truth)))
    return scored


def counts_at(images: list[ScoredImage], threshold: float, *, details: bool = False) -> dict:
    tp = fp = fn = positive_images = negative_images = false_positive_images = 0
    iou_sum = 0.0
    rows = []
    for image in images:
        retained = [iou for score, iou in image.predictions if score >= threshold]
        matched = [iou for iou in retained if iou is not None]
        image_tp = len(matched)
        image_fp = len(retained) - image_tp
        image_fn = image.instances - image_tp
        tp += image_tp
        fp += image_fp
        fn += image_fn
        iou_sum += sum(matched)
        positive_images += image.instances > 0
        negative_images += image.instances == 0
        false_positive_images += image.instances == 0 and image_fp > 0
        if details:
            rows.append({
                "image": image.path,
                "tags": image.tags,
                "tp": image_tp,
                "fp": image_fp,
                "fn": image_fn,
            })

    metrics = {
        "confidence": threshold,
        "positive_images": positive_images,
        "negative_images": negative_images,
        "false_positive_negative_images": false_positive_images,
        "negative_image_false_positive_rate": false_positive_images / negative_images if negative_images else None,
        # An exact one-sided binomial bound for zero events, assuming independent negative images.
        "zero_fp_rate_upper_95": (
            1 - 0.05 ** (1 / negative_images) if negative_images and not false_positive_images else None
        ),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "mean_matched_mask_iou": iou_sum / tp if tp else None,
    }
    if details:
        metrics["images"] = rows
        metrics["by_tag"] = {
            tag: counts_at([image for image in images if tag in image.tags], threshold)
            for tag in sorted({tag for image in images for tag in image.tags})
        }
    return metrics


def choose_threshold(
    rows: list[dict], min_precision: float, min_recall: float, max_negative_fp_rate: float
) -> dict | None:
    eligible = [
        row for row in rows
        if row["tp"] > 0
        and row["precision"] >= min_precision
        and row["recall"] >= min_recall
        and row["negative_image_false_positive_rate"] is not None
        and row["negative_image_false_positive_rate"] <= max_negative_fp_rate
    ]
    return max(
        eligible,
        key=lambda row: (
            row["precision"], -row["negative_image_false_positive_rate"], row["recall"], row["confidence"]
        ),
        default=None,
    )


def run(args: argparse.Namespace) -> dict:
    root = dataset_root(args.data.expanduser().resolve())
    manifest = load_manifest(root, args.split)
    imgsz = args.imgsz or DEFAULT_IMAGE_SIZE
    if args.split == "test":
        if args.calibration:
            confidence, calibrated_size = read_calibration(
                args.calibration, args.model, backend=args.backend, threads=args.threads
            )
            if args.imgsz is not None and args.imgsz != calibrated_size:
                raise ValueError("Use the image size saved in the calibration report for this test.")
            imgsz = calibrated_size
        else:
            confidence = args.confidence
        thresholds = [confidence]
    else:
        thresholds = sorted(set(args.thresholds))

    fingerprint = model_digest(args.model)
    model = load_model(args.model, backend=args.backend, threads=args.threads)
    if args.backend == "direct-ncnn" and args.imgsz is None and args.calibration is None:
        imgsz = model.imgsz
    scored = score_split(
        root, args.split, manifest, model, floor=thresholds[0], imgsz=imgsz, device=args.device, backend=args.backend
    )
    if fingerprint != model_digest(args.model):
        raise ValueError("The model changed during evaluation. Run again with a completed checkpoint or export.")
    report = {
        "split": args.split,
        "imgsz": imgsz,
        "mask_iou": MASK_IOU,
        "model_sha256": fingerprint,
        "backend": args.backend,
    }
    if args.backend == "direct-ncnn":
        report["threads"] = args.threads
    if args.split == "test":
        report["metrics"] = counts_at(scored, thresholds[0], details=True)
        return report

    rows = [counts_at(scored, threshold) for threshold in thresholds]
    selected = choose_threshold(rows, args.min_precision, args.min_recall, args.max_negative_fp_rate)
    if any(manifest.get(image.path, {}).get("source") == "taco" for image in scored):
        selected = None
        reason = "TACO proxy validation contains broader bottle labels. Use verified target labels and negatives."
    elif not rows[0]["positive_images"] or not rows[0]["negative_images"]:
        reason = "Calibration requires both labeled positive images and verified negative images."
    else:
        reason = None if selected else "No threshold met the precision, recall, and negative-image requirements."

    report["requirements"] = {
        "min_precision": args.min_precision,
        "min_recall": args.min_recall,
        "max_negative_fp_rate": args.max_negative_fp_rate,
    }
    report["candidates"] = rows
    report["selected_confidence"] = selected["confidence"] if selected else None
    report["abstain_reason"] = reason
    if selected:
        report["metrics"] = counts_at(scored, selected["confidence"], details=True)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--data", type=Path, required=True, help="Prepared dataset directory or its data.yaml")
    parser.add_argument("--split", choices=("val", "test"), required=True)
    parser.add_argument("--output", type=Path, help="Save the JSON report to this path and print a short summary")
    parser.add_argument("--imgsz", type=int, help=f"Inference resolution (default {DEFAULT_IMAGE_SIZE})")
    parser.add_argument("--device", help="Ultralytics device, e.g. cpu or 0")
    parser.add_argument("--backend", choices=RUNTIMES, default="ultralytics")
    parser.add_argument("--threads", type=int, default=DEFAULT_NCNN_THREADS, help="Native NCNN CPU threads")
    parser.add_argument("--thresholds", type=float, nargs="+", default=None, help="Validation confidence grid")
    parser.add_argument("--min-precision", type=float, default=0.95)
    parser.add_argument("--min-recall", type=float, default=0.50)
    parser.add_argument("--max-negative-fp-rate", type=float, default=0.0)
    fixed = parser.add_mutually_exclusive_group()
    fixed.add_argument("--confidence", type=float, help="Fixed confidence for test only")
    fixed.add_argument("--calibration", type=Path, help="Validation JSON report to use on test")
    args = parser.parse_args()
    if args.split == "test" and args.confidence is None and args.calibration is None:
        parser.error("test requires --calibration or one fixed --confidence")
    if args.split == "val" and (args.confidence is not None or args.calibration is not None):
        parser.error("use --thresholds for validation")
    if args.split == "test" and args.thresholds is not None:
        parser.error("confidence sweeps are available only on validation")
    args.thresholds = args.thresholds or DEFAULT_THRESHOLDS
    if args.imgsz is not None and (args.imgsz < 32 or args.imgsz % 32):
        parser.error("--imgsz must be a positive multiple of 32")
    if args.threads < 1 or (args.backend == "direct-ncnn" and args.device not in (None, "cpu")):
        parser.error("Use one or more CPU threads for direct NCNN.")
    confidence_values = [args.confidence] if args.confidence is not None else args.thresholds
    if any(not 0 < value < 1 for value in confidence_values):
        parser.error("confidence values must be between 0 and 1, exclusive")
    if not (0 < args.min_precision <= 1 and 0 < args.min_recall <= 1 and 0 <= args.max_negative_fp_rate <= 1):
        parser.error("validation precision and recall minima must be in (0, 1], and the FP-rate ceiling in [0, 1]")

    try:
        report = run(args)
        payload = json.dumps(report, indent=2, allow_nan=False)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(payload + "\n", encoding="utf-8")
            if report.get("abstain_reason"):
                print(f"Calibration abstained. {report['abstain_reason']}")
            else:
                metrics = report["metrics"]
                print(
                    f"Confidence {metrics['confidence']:g}: "
                    f"{metrics['tp']} TP, {metrics['fp']} FP, {metrics['fn']} FN. "
                    f"{metrics['false_positive_negative_images']}/{metrics['negative_images']} "
                    "negative images had a false positive."
                )
            print(f"Saved report to {args.output}")
        else:
            print(payload)
    except (ImportError, ValueError, OSError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
