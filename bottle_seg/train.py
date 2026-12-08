"""Fine-tune a lightweight instance-segmentation checkpoint."""

import argparse
import math
import os
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True, type=Path, help="Prepared data.yaml")
    parser.add_argument("--pretrained", default="yolo26n-seg.pt")
    parser.add_argument("--project", default=Path("bottle_seg/runs"), type=Path)
    parser.add_argument("--name", default="water-bottles")
    parser.add_argument("--device", help="0 for the first NVIDIA GPU, mps for Apple Silicon, or cpu")
    parser.add_argument("--epochs", type=int, default=100)
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--batch", type=int, default=8)
    parser.add_argument("--workers", type=int, default=0)
    parser.add_argument("--learning-rate", type=float, help="Override the automatic optimizer with AdamW at this rate")
    args = parser.parse_args()
    if not args.data.is_file():
        parser.error(f"Dataset YAML does not exist: {args.data}")
    if min(args.epochs, args.imgsz, args.batch) < 1 or args.workers < 0:
        parser.error("Epochs, image size, and batch must be positive, and workers cannot be negative.")
    if args.imgsz % 32:
        parser.error("Image size must be a multiple of 32.")
    if args.learning_rate is not None and (not math.isfinite(args.learning_rate) or args.learning_rate <= 0):
        parser.error("Learning rate must be positive and finite.")

    if args.device == "mps":
        os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")

    import yaml
    from ultralytics import YOLO

    try:
        with args.data.open(encoding="utf-8") as source:
            config = yaml.safe_load(source)
    except (OSError, yaml.YAMLError) as error:
        parser.error(str(error))
    if not isinstance(config, dict):
        parser.error("Dataset YAML must be a mapping.")
    if config.get("names") not in ({0: "plastic_water_bottle"}, ["plastic_water_bottle"]):
        parser.error("Dataset must define one class at index 0 named plastic_water_bottle.")
    if not config.get("train") or not config.get("val"):
        parser.error("Training requires both train and validation splits.")

    model = YOLO(args.pretrained)
    if model.task != "segment":
        parser.error("Use an instance-segmentation checkpoint, for example yolo26n-seg.pt.")
    model.train(
        data=str(args.data.resolve()),
        project=str(args.project.resolve()),
        name=args.name,
        device=args.device,
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        workers=args.workers,
        optimizer="AdamW" if args.learning_rate is not None else "auto",
        lr0=args.learning_rate if args.learning_rate is not None else 0.01,
        warmup_bias_lr=0.0,
        warmup_epochs=1.0 if args.learning_rate is not None else 3.0,
        seed=42,
        patience=25,
        degrees=180.0,
        scale=0.25,
        flipud=0.15,
        fliplr=0.5,
        mosaic=0.25,
        close_mosaic=min(10, args.epochs // 3),
        overlap_mask=False,
        plots=False,
    )
    print(f"Trained checkpoint: {model.trainer.best}")


if __name__ == "__main__":
    main()
