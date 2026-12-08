"""Measure sustained segmentation throughput from two Pi cameras or replay folders."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import dataclass, field
from itertools import cycle
import json
import math
import os
import platform
from pathlib import Path
import statistics
import sys
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from numpy import ndarray


@dataclass
class Sample:
    image: ndarray
    sensor_timestamp_ns: int | None = None


class CameraSource:
    def __init__(self, camera, number, info):
        self.camera = camera
        self.name = f"camera_{number}"
        mode = camera.camera_configuration()["main"]
        self.details = {
            "camera_number": number, "model": info.get("Model"), "size": mode["size"],
            "pixel_format": mode["format"],
        }
        self.last_timestamp_ns = 0

    def read(self):
        try:
            job = self.camera.capture_request(wait=False)
            request = self.camera.wait(job, timeout=2.0)
        except TimeoutError as error:
            raise RuntimeError(f"{self.name} did not provide a frame in 2 seconds.") from error
        try:
            stamp = request.get_metadata().get("SensorTimestamp")
            if not isinstance(stamp, int) or stamp <= 0:
                raise RuntimeError(f"{self.name} did not provide a valid SensorTimestamp.")
            if stamp <= self.last_timestamp_ns:
                return None
            self.last_timestamp_ns = stamp
            return Sample(request.make_array("main"), stamp)
        finally:
            request.release()


class ReplaySource:
    def __init__(self, index, folder, size):
        import cv2

        from .predict import source_images

        self.name = f"replay_{index}"
        width, height = size
        frames = []
        for path in source_images(folder):
            image = cv2.imread(str(path), cv2.IMREAD_COLOR)
            if image is None:
                raise ValueError(f"Could not decode replay frame {path}.")
            original_height, original_width = image.shape[:2]
            scale = min(width / original_width, height / original_height)
            scaled_width = max(1, round(original_width * scale))
            scaled_height = max(1, round(original_height * scale))
            frame = cv2.resize(image, (scaled_width, scaled_height), interpolation=cv2.INTER_AREA)
            left = (width - scaled_width) // 2
            top = (height - scaled_height) // 2
            frames.append(
                cv2.copyMakeBorder(
                    frame, top, height - scaled_height - top, left, width - scaled_width - left,
                    cv2.BORDER_CONSTANT, value=(114, 114, 114),
                )
            )
        self.frames = cycle(frames)
        self.details = {"source_images": len(frames), "folder": str(folder), "size": size}

    def read(self):
        return Sample(next(self.frames))


def open_cameras(stack, numbers, size, camera_fps):
    try:
        from picamera2 import Picamera2
    except ImportError as error:
        raise RuntimeError(
            "Live capture needs Raspberry Pi OS Picamera2 (apt install python3-picamera2). "
            "Make it visible in the Python environment used for the benchmark."
        ) from error
    available = Picamera2.global_camera_info()
    if len(set(numbers)) != len(numbers) or max(numbers) >= len(available):
        raise ValueError(f"Choose two distinct camera numbers among the {len(available)} available cameras.")
    sources = []
    frame_duration = max(1, round(1_000_000 / camera_fps))
    for number in numbers:
        camera = Picamera2(number)
        stack.callback(camera.close)
        # Picamera2's RGB888 arrays store pixels in OpenCV's BGR order.
        config = camera.create_video_configuration(
            main={"size": size, "format": "RGB888"},
            raw=None,
            display=None,
            encode=None,
            buffer_count=4,
            queue=True,
            controls={"FrameDurationLimits": (frame_duration, frame_duration)},
        )
        camera.configure(config)
        sources.append(CameraSource(camera, number, available[number]))
    for source in sources:
        source.camera.start()
    return sources


def p95(samples):
    if not samples:
        return None
    return round(sorted(samples)[math.ceil(0.95 * len(samples)) - 1], 2)


@dataclass
class FrameStats:
    finishes: list[float] = field(default_factory=list)
    processing_ms: list[float] = field(default_factory=list)
    sensor_ms: list[float] = field(default_factory=list)
    repeated_frames: int = 0
    frames_with_masks: int = 0
    masks: int = 0

    def report(self, duration, target):
        count = len(self.finishes)
        fps = count / duration
        ends = self.finishes + [duration]
        gaps = (later - earlier for earlier, later in zip([0.0] + self.finishes, ends))
        return {
            "completed_frames": count,
            "fps": round(fps, 3),
            "meets_rate": fps >= target,
            "repeated_frames_skipped": self.repeated_frames,
            "frames_with_masks": self.frames_with_masks,
            "masks": self.masks,
            "capture_to_completion_median_ms": (
                round(statistics.median(self.processing_ms), 2) if self.processing_ms else None
            ),
            "capture_to_completion_p95_ms": p95(self.processing_ms),
            "sensor_to_completion_p95_ms": p95(self.sensor_ms),
            "longest_completion_gap_ms": round(1_000 * max(gaps), 2),
        }


def run_window(sources, infer, seconds, stats=None):
    start = time.monotonic()
    deadline = start + seconds
    clock_boot = getattr(time, "CLOCK_BOOTTIME", None)
    for source in cycle(sources):
        begun = time.monotonic()
        if begun >= deadline:
            return
        sample = source.read()
        if sample is None:
            if stats is not None:
                stats[source.name].repeated_frames += 1
            time.sleep(0.001)
            continue
        if time.monotonic() >= deadline:
            return
        masks = infer(sample.image)
        finished = time.monotonic()
        if finished >= deadline:
            return
        if stats is not None:
            entry = stats[source.name]
            entry.finishes.append(finished - start)
            entry.processing_ms.append(1_000 * (finished - begun))
            entry.frames_with_masks += bool(masks)
            entry.masks += len(masks)
            if sample.sensor_timestamp_ns is not None and clock_boot is not None:
                sensor_ms = (time.clock_gettime_ns(clock_boot) - sample.sensor_timestamp_ns) / 1_000_000
                if sensor_ms >= 0:
                    entry.sensor_ms.append(sensor_ms)


def file_text(path):
    try:
        return Path(path).read_text(encoding="utf-8").strip("\x00\r\n")
    except OSError:
        return None


def board_info():
    try:
        os_name = platform.freedesktop_os_release().get("PRETTY_NAME")
    except (AttributeError, OSError):
        os_name = platform.system()
    memory = file_text("/proc/meminfo")
    return {
        "board_model": file_text("/proc/device-tree/model"),
        "os": os_name,
        "kernel": platform.release(),
        "architecture": platform.machine(),
        "python": platform.python_version(),
        "memory": memory.splitlines()[0].partition(":")[2].strip() if memory else None,
    }


def configure_inference(args):
    # Keep the small mask-prototype matrix products from competing with NCNN
    # for all CPU cores. Read before importing NumPy or OpenCV.
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    os.environ.setdefault("OMP_NUM_THREADS", str(args.threads))
    import cv2

    from .predictions import load_model, model_digest, predict_masks, read_calibration

    args.model = args.model.expanduser()
    cv2.setNumThreads(1)
    backend = args.backend
    if backend == "auto":
        backend = "direct-ncnn" if args.model.is_dir() else "ultralytics"
    export_size = None
    if backend == "direct-ncnn":
        from .pi_backend import PiSegmenter

        if args.device != "cpu":
            raise ValueError("The direct NCNN backend runs on CPU.")
        model = PiSegmenter(args.model, threads=args.threads)
        export_size = model.imgsz
    else:
        import torch

        torch.set_num_threads(args.threads)
        model = load_model(args.model)

    confidence, image_size = args.confidence, args.imgsz
    if args.calibration is not None:
        confidence, calibrated_size = read_calibration(
            args.calibration, args.model, backend=backend, threads=args.threads
        )
        if image_size is not None and image_size != calibrated_size:
            raise ValueError("The calibration and requested inference size differ.")
        image_size = calibrated_size
    confidence = 0.50 if confidence is None else confidence
    image_size = image_size or export_size or 320
    if backend == "direct-ncnn":
        if image_size != export_size:
            raise ValueError(f"The NCNN export requires --imgsz {export_size}.")

        def infer(image):
            return model.predict(image, confidence=confidence)
    else:
        def infer(image):
            return predict_masks(
                model, image, confidence=confidence, imgsz=image_size, device=args.device
            )[1]

    return infer, {
        "backend": backend, "device": args.device, "threads": args.threads,
        "confidence": confidence, "imgsz": image_size,
        "model": str(args.model), "model_sha256": model_digest(args.model),
        "calibration": str(args.calibration) if args.calibration else None,
        "openblas_threads": os.environ["OPENBLAS_NUM_THREADS"],
        "omp_threads": os.environ["OMP_NUM_THREADS"],
    }


def benchmark(args):
    infer, settings = configure_inference(args)
    size = (args.width, args.height)
    live = args.cameras is not None
    with ExitStack() as stack:
        if live:
            sources = open_cameras(stack, args.cameras, size, args.camera_fps)
        else:
            sources = [ReplaySource(index, folder, size) for index, folder in enumerate(args.replay)]
        print(f"Warming up for {args.warmup:g} s, then measuring for {args.seconds:g} s.", flush=True)
        run_window(sources, infer, args.warmup)
        stats = {source.name: FrameStats() for source in sources}
        run_window(sources, infer, args.seconds, stats)

    inputs = {
        source.name: source.details | stats[source.name].report(args.seconds, args.target_fps)
        for source in sources
    }
    passed = all(result["meets_rate"] for result in inputs.values()) if live else None
    total = sum(entry["completed_frames"] for entry in inputs.values())
    report = {
        "mode": "live" if live else "replay",
        "passed_live_target": passed,
        "target_fps_per_camera": args.target_fps,
        "target_camera_capture_fps": args.camera_fps if live else None,
        "measurement_seconds": args.seconds,
        "warmup_seconds": args.warmup,
        "model_settings": settings,
        "host": board_info(),
        "aggregate_completed_frames": total,
        "aggregate_fps": round(total / args.seconds, 3),
        "inputs": inputs,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for name, result in inputs.items():
        print(f"{name}: {result['fps']:.3f} FPS ({result['completed_frames']} complete frames)")
    print(f"Total: {report['aggregate_fps']:.3f} FPS. Report: {args.output}")
    if live:
        print("Both cameras met the throughput target." if passed else "The live target was missed.")
    else:
        print("Photo replay is a diagnostic. Live-camera throughput was not measured.")
    return 2 if passed is False else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--backend", choices=("auto", "direct-ncnn", "ultralytics"), default="auto")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--cameras", nargs=2, type=int, metavar=("CAM0", "CAM1"))
    source.add_argument("--replay", nargs=2, type=Path, metavar=("FOLDER0", "FOLDER1"))
    cutoff = parser.add_mutually_exclusive_group()
    cutoff.add_argument("--confidence", type=float, help="Manual score cutoff (default 0.50).")
    cutoff.add_argument("--calibration", type=Path, help="Validation report for this runtime and model.")
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=480)
    parser.add_argument("--camera-fps", type=float, default=30.0)
    parser.add_argument("--imgsz", type=int, help="Model input size (export size for NCNN; otherwise 320).")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--seconds", type=float, default=120.0)
    parser.add_argument("--warmup", type=float, default=10.0)
    parser.add_argument("--target-fps", type=float, default=10.0)
    parser.add_argument("--output", type=Path, default=Path("bottle_seg/bottle-results/pi-benchmark.json"))
    args = parser.parse_args(argv)
    for name in ("seconds", "target_fps", "camera_fps", "width", "height", "threads"):
        value = getattr(args, name)
        if not math.isfinite(value) or value <= 0:
            parser.error(f"--{name.replace('_', '-')} must be positive.")
    if not math.isfinite(args.warmup) or args.warmup < 0:
        parser.error("--warmup must be nonnegative.")
    if args.imgsz is not None and (args.imgsz <= 0 or args.imgsz % 32 != 0):
        parser.error("--imgsz must be a positive multiple of 32.")
    if args.confidence is not None and not 0 < args.confidence < 1:
        parser.error("--confidence must be between 0 and 1.")
    if args.cameras is not None:
        if min(args.cameras) < 0 or len(set(args.cameras)) != 2:
            parser.error("--cameras requires two distinct nonnegative camera numbers.")
        if args.width % 2 or args.height % 2:
            parser.error("Live camera width and height have to be even.")
    try:
        return benchmark(args)
    except KeyboardInterrupt:
        print("Benchmark stopped.", file=sys.stderr)
        return 130
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        print(f"Benchmark failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
