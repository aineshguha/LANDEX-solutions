"""Export a fixed-size NCNN model for the Raspberry Pi CPU."""

import argparse
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path, help="Fine-tuned .pt checkpoint")
    parser.add_argument("--out", required=True, type=Path, help="New folder ending in _ncnn_model")
    parser.add_argument("--imgsz", type=int, default=320)
    parser.add_argument("--fp32", action="store_true", help="Export FP32 weights instead of FP16")
    args = parser.parse_args()
    if not args.model.is_file() or args.model.suffix.lower() != ".pt":
        parser.error("Supply a trained .pt checkpoint.")
    if args.imgsz < 32 or args.imgsz % 32:
        parser.error("Image size must be a positive multiple of 32.")
    if args.out.exists() or not args.out.name.endswith("_ncnn_model"):
        parser.error("Output must be a new directory ending in _ncnn_model.")

    from .predictions import load_model

    try:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=args.out.parent) as temp:
            checkpoint = Path(temp) / "water-bottles.pt"
            copyfile(args.model, checkpoint)
            model = load_model(checkpoint)
            output = Path(model.export(
                format="ncnn", imgsz=args.imgsz, device="cpu", quantize=None if args.fp32 else 16,
            ))
            # PNNX's sample program refers to temporary paths and needs PyTorch.
            (output / "model_ncnn.py").unlink(missing_ok=True)
            output.rename(args.out)
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        parser.error(str(error))
    print(f"Exported {args.imgsz}px NCNN model to {args.out}")


if __name__ == "__main__":
    main()
