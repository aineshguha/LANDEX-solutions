"""Write an offline photo report, confidence scores, and per-bottle masks."""

import argparse
from html import escape
import json
from pathlib import Path
import sys


IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
COLORS = [(60, 225, 110), (255, 180, 50), (70, 110, 255), (240, 100, 230)]


def source_images(source):
    if source.is_file() and source.suffix.lower() in IMAGE_SUFFIXES:
        return [source]
    if source.is_dir():
        images = sorted(
            path for path in source.iterdir() if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
        )
        if images:
            return images
    raise ValueError(f"Supply a supported photo or a folder containing photos: {source}")


def save_image(path, array):
    import cv2

    success, encoded = cv2.imencode(path.suffix, array)
    if not success:
        raise ValueError(f"Could not encode {path.name}")
    path.write_bytes(encoded.tobytes())


def render_result(image, predictions, directory):
    import cv2
    import numpy as np

    overlay = image.copy()
    objects = []
    for index, prediction in enumerate(predictions, 1):
        mask = prediction.mask
        color = COLORS[(index - 1) % len(COLORS)]
        overlay[mask] = (0.50 * overlay[mask] + 0.50 * np.array(color)).astype(np.uint8)
        mask_image = mask.astype(np.uint8) * 255
        contours, _ = cv2.findContours(mask_image, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(overlay, contours, -1, color, 2)
        bounds = None
        if contours:
            x, y, width, height = cv2.boundingRect(cv2.findNonZero(mask_image))
            bounds = [x, y, x + width, y + height]
            label = f"{index}: {prediction.confidence:.0%}"
            label_y = min(max(y - 5, 24), overlay.shape[0] - 4)
            cv2.putText(overlay, label, (x, label_y), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 4)
            cv2.putText(overlay, label, (x, label_y), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)
        mask_name = f"mask-{index}.png"
        save_image(directory / mask_name, mask_image)
        objects.append(
            {
                "class": "plastic_water_bottle",
                "confidence": round(prediction.confidence, 6),
                "mask_pixels": int(mask.sum()),
                "bounds_xyxy": bounds,
                "mask": mask_name,
            }
        )
    save_image(directory / "original.jpg", image)
    save_image(directory / "overlay.jpg", overlay)
    return objects


def write_report(output, rows, confidence, imgsz):
    sections = []
    for row in rows:
        title = escape(row["file"])
        if "error" in row:
            sections.append(f'<section><h2>{title}</h2><p>{escape(row["error"])}</p></section>')
            continue
        folder = row["directory"]
        links = " ".join(
            f'<a href="{folder}/{obj["mask"]}">Mask {index} ({obj["confidence"]:.0%})</a>'
            for index, obj in enumerate(row["detections"], 1)
        )
        count = len(row["detections"])
        result = f"{count} detection{'s' if count != 1 else ''}" if count else "No bottle detected"
        sections.append(
            f'<section><h2>{title}</h2><p>{result} {links}</p><div class="photos">'
            f'<figure><img src="{folder}/original.jpg" alt="Original photo"><figcaption>Original</figcaption></figure>'
            f'<figure><img src="{folder}/overlay.jpg" alt="Predicted mask overlay"><figcaption>Prediction</figcaption></figure>'
            '</div></section>'
        )
    html = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Water bottle predictions</title><style>
body {{margin: 2rem auto; padding: 0 1rem; max-width: 72rem; font: 1rem/1.5 system-ui, sans-serif;}}
section {{margin-top: 2rem; border-top: 1px solid #aaa;}}
.photos {{display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 18rem), 1fr)); gap: 1rem;}}
figure {{margin: 0;}} img {{display: block; max-width: 100%; max-height: 68vh;}}
a {{margin-left: .75rem;}} h2 {{overflow-wrap: anywhere;}}
</style></head><body><h1>Water bottle predictions</h1>
<p>Confidence threshold {confidence:.0%} · Model input size {imgsz}px</p>
{''.join(sections)}</body></html>
"""
    (output / "index.html").write_text(html, encoding="utf-8")
    (output / "predictions.json").write_text(
        json.dumps({"confidence_threshold": confidence, "imgsz": imgsz, "images": rows}, indent=2) + "\n",
        encoding="utf-8",
    )


def main():
    from .predictions import (
        DEFAULT_IMAGE_SIZE,
        DEFAULT_NCNN_THREADS,
        RUNTIMES,
        load_model,
        predict_masks,
        read_calibration,
    )

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path, help="Trusted fine-tuned .pt or exported model")
    parser.add_argument("--source", required=True, type=Path, help="Local photo or folder of photos")
    parser.add_argument("--output", required=True, type=Path, help="New report directory")
    thresholds = parser.add_mutually_exclusive_group(required=True)
    thresholds.add_argument("--confidence", type=float, help="Manual threshold for photo experiments")
    thresholds.add_argument("--calibration", type=Path, help="Validation calibration JSON for this model")
    parser.add_argument("--imgsz", type=int, help="Model inference size, defaults to 640 for manual thresholds")
    parser.add_argument("--device", default="cpu", help="Inference device, defaults to cpu")
    parser.add_argument("--backend", choices=RUNTIMES, default="ultralytics")
    parser.add_argument("--threads", type=int, default=DEFAULT_NCNN_THREADS, help="Native NCNN CPU threads")
    args = parser.parse_args()

    try:
        imgsz = DEFAULT_IMAGE_SIZE if args.imgsz is None else args.imgsz
        confidence = args.confidence
        if args.calibration:
            confidence, imgsz = read_calibration(args.calibration, args.model, backend=args.backend, threads=args.threads)
            if args.imgsz is not None and args.imgsz != imgsz:
                raise ValueError(f"Calibration used image size {imgsz}")
        if not 0 < confidence < 1:
            raise ValueError("Confidence must be greater than 0 and less than 1.")
        if imgsz < 32 or imgsz % 32:
            raise ValueError("Image size must be a positive multiple of 32.")
        if args.threads < 1 or (args.backend == "direct-ncnn" and args.device != "cpu"):
            raise ValueError("Use one or more CPU threads for direct NCNN.")
        images = source_images(args.source)
        model = load_model(args.model, backend=args.backend, threads=args.threads)
        if args.backend == "direct-ncnn" and args.imgsz is None and args.calibration is None:
            imgsz = model.imgsz
        if args.backend == "direct-ncnn" and imgsz != model.imgsz:
            raise ValueError(f"Requested {imgsz}px. Match the export size of {model.imgsz}px.")
        args.output.mkdir(parents=True, exist_ok=False)
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        parser.error(str(error))

    rows = []
    failed = False
    for index, path in enumerate(images, 1):
        folder = args.output / f"photo-{index}"
        try:
            image, predictions = predict_masks(
                model, path, confidence=confidence, imgsz=imgsz, device=args.device, backend=args.backend
            )
            folder.mkdir()
            detections = render_result(image, predictions, folder)
            rows.append({"file": path.name, "directory": folder.name, "detections": detections})
            print(f"{path.name}: {len(detections)} detection(s)")
        except (OSError, RuntimeError, ValueError) as error:
            rows.append({"file": path.name, "error": str(error)})
            print(f"{path.name}: {error}", file=sys.stderr)
            failed = True

    write_report(args.output, rows, confidence, imgsz)
    print(f"Open {args.output.resolve() / 'index.html'} to compare the photos and masks.")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
