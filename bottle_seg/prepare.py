"""Build a single-class YOLO instance-segmentation dataset from COCO polygons."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
import random
import sys
from tempfile import TemporaryDirectory
from urllib.parse import quote
from urllib.request import Request, urlopen

from PIL import Image, ImageOps


CLASS_NAME = "plastic_water_bottle"
TACO_ANNOTATIONS = (
    "https://raw.githubusercontent.com/pedropro/TACO/"
    "70479ad9adc3da971a8ae75ac97eb1026910eec7/data/annotations.json"
)
TACO_MIRROR = (
    "https://huggingface.co/datasets/pictograph/taco/resolve/"
    "bfac5b10c53ae66922a252bd00a4eacb95a43591/train/"
)
TACO_TARGET = "Clear plastic bottle"
SPLITS = ("train", "val", "test")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="New YOLO dataset directory")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--taco", action="store_true", help="Download the public TACO proxy")
    source.add_argument("--taco-coco", type=Path, help="Use an existing official TACO COCO export")
    parser.add_argument("--taco-root", type=Path, help="Directory containing local TACO photos")
    parser.add_argument("--taco-cache", type=Path, help="Download cache (default: .taco-cache beside --out)")
    parser.add_argument("--taco-max-images", type=int, help="Limit the number of TACO positive source photos")
    parser.add_argument("--taco-proxy-val", action="store_true", help="Split TACO for exploratory validation")
    for split in SPLITS:
        parser.add_argument(f"--{split}-coco", type=Path, help=f"Reviewed COCO polygons for {split}")
        parser.add_argument(f"--{split}-root", type=Path, help=f"Image root for {split} COCO")
    args = parser.parse_args()
    if not (args.taco or args.taco_coco or any(getattr(args, f"{split}_coco") for split in SPLITS)):
        parser.error("provide --taco, --taco-coco, or a reviewed COCO split")
    if args.taco_proxy_val and (args.val_coco or not (args.taco or args.taco_coco)):
        parser.error("--taco-proxy-val requires a TACO source and cannot be combined with --val-coco")
    if args.taco_root and not args.taco_coco:
        parser.error("--taco-root requires --taco-coco")
    if args.taco_max_images is not None and args.taco_max_images <= 0:
        parser.error("--taco-max-images must be positive")
    for split in SPLITS:
        if getattr(args, f"{split}_root") and not getattr(args, f"{split}_coco"):
            parser.error(f"--{split}-root requires --{split}-coco")
    return args


def download(url, destination, max_bytes):
    if destination.exists():
        return
    with urlopen(Request(url, headers={"User-Agent": "ISEF-Bottle-Segmentation/1.0"}), timeout=25) as response:
        payload = response.read(max_bytes + 1)
    if not payload or len(payload) > max_bytes:
        raise ValueError(f"Unexpected download size for {url}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as temp:
        partial = Path(temp) / destination.name
        partial.write_bytes(payload)
        partial.replace(destination)


def read_coco(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    categories = {item["id"]: item["name"].strip() for item in data["categories"]}
    images = {item["id"]: item for item in data["images"]}
    if len(images) != len(data["images"]) or len(categories) != len(data["categories"]):
        raise ValueError(f"{path}: duplicate COCO image or category id")
    annotations = defaultdict(list)
    for item in data["annotations"]:
        if item["image_id"] not in images or item["category_id"] not in categories:
            raise ValueError(f"{path}: annotation refers to a missing image or category")
        annotations[item["image_id"]].append(item)
    return categories, images, annotations


def image_path(root, file_name):
    root = root.resolve()
    path = (root / file_name).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"COCO file_name must stay within its image root: {file_name}")
    return path


def load_photo(path, info, *, preserve_jpeg=False):
    original = path.read_bytes()
    expected = (int(info["width"]), int(info["height"]))
    with Image.open(BytesIO(original)) as image:
        use_original = (
            preserve_jpeg and image.format == "JPEG" and image.mode == "RGB"
            and image.size == expected and max(expected) <= 1280
            and not image.getexif() and "xmp" not in image.info
        )
        if image.size != expected:
            image = ImageOps.exif_transpose(image)
        if image.size != expected:
            raise ValueError(f"{path}: image size {image.size} disagrees with COCO {expected}")
        return image.convert("RGB"), sha256(original).hexdigest(), original if use_original else None


def polygon_area(points):
    return abs(sum(x * v - y * u for (x, y), (u, v) in zip(points, points[1:] + points[:1]))) / 2


def polygon(item, size):
    rings = item.get("segmentation")
    if item.get("iscrowd") or not isinstance(rings, list) or len(rings) != 1:
        raise ValueError("expected one visible COCO polygon per instance (no RLE, crowds or multipart masks)")
    values = rings[0]
    if not isinstance(values, list) or len(values) < 6 or len(values) % 2:
        raise ValueError("polygon requires at least three x/y pairs")
    width, height = size
    points = []
    for x, y in zip(values[::2], values[1::2]):
        if not (isinstance(x, (int, float)) and isinstance(y, (int, float)) and
                math.isfinite(x) and math.isfinite(y) and 0 <= x <= width and 0 <= y <= height):
            raise ValueError("polygon coordinates must lie within the image")
        if not points or (x, y) != points[-1]:
            points.append((x, y))
    if len(points) > 1 and points[0] == points[-1]:
        points.pop()
    if len(set(points)) < 3 or polygon_area(points) <= 0:
        raise ValueError("polygon has no visible area")
    return points


def bounds(points):
    x, y = zip(*points)
    return min(x), min(y), max(x), max(y)


def qualifies(points, size):
    width, height = size
    x0, y0, x1, y1 = bounds(points)
    scale = 640 / max(width, height)
    return polygon_area(points) >= 0.006 * width * height and min(x1 - x0, y1 - y0) * scale >= 20


def crop_box(box, size):
    x0, y0, x1, y1 = box
    width, height = size
    pad = 0.47 * max(x1 - x0, y1 - y0)
    return (max(0, math.floor(x0 - pad)), max(0, math.floor(y0 - pad)),
            min(width, math.ceil(x1 + pad)), min(height, math.ceil(y1 + pad)))


def crop_masks(polygons, crop):
    x0, y0, x1, y1 = crop
    result = []
    for points in polygons:
        left, top, right, bottom = bounds(points)
        if right <= x0 or left >= x1 or bottom <= y0 or top >= y1:
            continue
        # Reject crops that clip any labeled bottle. Every visible target needs a mask.
        if not (x0 <= left <= right <= x1 and y0 <= top <= bottom <= y1):
            return None
        translated = [(x - x0, y - y0) for x, y in points]
        if not qualifies(translated, (x1 - x0, y1 - y0)):
            return None
        result.append(translated)
    return result


def taco_views(info, targets, negative_box):
    size = int(info["width"]), int(info["height"])
    try:
        masks = [polygon(item, size) for item in targets]
    except ValueError:
        return []
    full = (0, 0, *size)
    views = [("full", full, masks)] if all(qualifies(mask, size) for mask in masks) else []
    if negative_box is not None:
        crop = crop_box(negative_box, size)
        if crop != full:
            views.append(("crop", crop, []))
    else:
        for focus in sorted(masks, key=polygon_area, reverse=True):
            x0, y0, x1, y1 = bounds(focus)
            if min(x1 - x0, y1 - y0) < 32 or polygon_area(focus) < 1_500:
                continue
            crop = crop_box((x0, y0, x1, y1), size)
            if crop == full or (views and polygon_area(focus) >= 0.12 * size[0] * size[1]):
                break
            cropped = crop_masks(masks, crop)
            if cropped:
                views.append(("crop", crop, cropped))
                break
    return views


def save_view(stage, split, stem, image, polygons, metadata, *, original_jpeg=None):
    image_relative = f"images/{split}/{stem}.jpg"
    label_relative = f"labels/{split}/{stem}.txt"
    width, height = image.size
    lines = []
    for points in polygons:
        values = " ".join(f"{x / width:.8f} {y / height:.8f}" for x, y in points)
        lines.append(f"0 {values}\n")
    if original_jpeg is None:
        image.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
        image.save(stage / image_relative, quality=92)
    else:
        (stage / image_relative).write_bytes(original_jpeg)
    (stage / label_relative).write_text("".join(lines), encoding="utf-8")
    return {**metadata, "split": split, "image": image_relative, "labels": label_relative,
            "instances": len(polygons)}


def checked_split(assignments, group, split, source):
    other = assignments.setdefault(group, split)
    if other != split:
        raise ValueError(f"{source}: same original image or capture group appears in {other} and {split}")


def exact_rows(stage, split, coco_path, root, assignments):
    categories, images, annotations = read_coco(coco_path)
    targets = {key for key, name in categories.items() if name == CLASS_NAME}
    if len(targets) > 1 or not images:
        raise ValueError(f"{coco_path}: expected one target category at most and a nonempty image list")
    if not targets and any(annotations.values()):
        raise ValueError(f"{coco_path}: name the target category {CLASS_NAME!r}")
    for index, (image_id, info) in enumerate(images.items(), 1):
        file_name = info["file_name"]
        photo, digest, original_jpeg = load_photo(
            image_path(root, file_name), info, preserve_jpeg=split != "train"
        )
        group = info.get("capture_group", info.get("group_id"))
        checked_split(assignments, ("sha256", digest), split, file_name)
        if group is not None:
            checked_split(assignments, ("capture_group", str(group)), split, file_name)
        try:
            masks = [polygon(item, photo.size) for item in annotations[image_id]
                     if item["category_id"] in targets]
        except ValueError as error:
            raise ValueError(f"{coco_path}: {file_name}: {error}") from error
        tags = info.get("tags", [])
        if not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags):
            raise ValueError(f"{coco_path}: {file_name}: tags must be a list of strings")
        meta = {"source": "verified_coco", "source_image": file_name, "source_id": image_id,
                "sha256": digest, "capture_group": group, "tags": tags}
        if info.get("license") is not None:
            meta["license"] = info["license"]
        if info.get("source_url"):
            meta["source_url"] = info["source_url"]
        yield save_view(stage, split, f"reviewed_{index:05d}", photo, masks, meta, original_jpeg=original_jpeg)


# Reviewed full frames with a close-up lookalike and no apparent plastic water bottle.
TACO_NEGATIVES = {
    32: "Drink can", 67: "Glass jar", 299: "Glass bottle", 309: "Drink can",
    353: "Disposable plastic cup", 355: "Disposable plastic cup", 392: "Disposable plastic cup",
    417: "Drink carton", 438: "Drink can", 489: "Drink can", 495: "Drink can",
    502: "Disposable plastic cup", 525: "Drink can", 537: "Drink can", 619: "Glass bottle",
    651: "Glass bottle", 793: "Glass bottle", 806: "Disposable plastic cup", 818: "Drink can",
    839: "Glass jar", 1056: "Drink can", 1336: "Glass bottle", 1483: "Drink can", 1498: "Drink carton",
}

# Same bottle or likely same capture scene in the official TACO annotations.
TACO_RELATED_PHOTOS = (
    (974, 975), (1077, 1096, 1103, 1118, 1121, 1155, 1160, 1164), (1081, 1110),
    (1084, 1147), (1094, 1139), (1106, 1133), (1112, 1132), (1120, 1159),
    (1131, 1157), (1249, 1250), (1271, 1272), (1342, 1343, 1345, 1348),
    (1470, 1492, 1494), (1474, 1475),
)
TACO_GROUPS = {image_id: group[0] for group in TACO_RELATED_PHOTOS for image_id in group}

# Visible branding or contents identify a different product. Omit these scenes from the
# proxy because a water bottle could still be present elsewhere in the source frame.
TACO_OTHER_DRINKS = {
    13, 27, 75, 76, 89, 389, 410, 444, 526, 724, 753, 764, 789, 866, 1019,
    1025, 1045, 1063, 1113, 1120, 1159, 1227, 1238, 1246, 1248, 1314, 1369, 1471,
}


def select_taco(coco_path, maximum, proxy_val):
    categories, images, annotations = read_coco(coco_path)
    if TACO_TARGET not in categories.values():
        raise ValueError(f"{coco_path}: expected the original TACO category {TACO_TARGET!r}")
    positives, negatives = [], []
    for image_id, info in images.items():
        if image_id in TACO_OTHER_DRINKS:
            continue
        items = annotations[image_id]
        if any(categories[item["category_id"]] == "Other plastic bottle" for item in items):
            continue
        targets = [item for item in items if categories[item["category_id"]] == TACO_TARGET]
        negative_box = None
        focus = TACO_NEGATIVES.get(image_id)
        if not targets:
            lookalikes = [item for item in items if categories[item["category_id"]] == focus]
            if not lookalikes:
                continue
            x, y, w, h = max(lookalikes, key=lambda item: item["area"])["bbox"]
            negative_box = (x, y, x + w, y + h)
        views = taco_views(info, targets, negative_box)
        if views:
            (positives if targets else negatives).append((info, views, focus))
    if not positives:
        raise ValueError(f"{coco_path}: no TACO images have usable clear-plastic-bottle masks")
    for records in (positives, negatives):
        records.sort(key=lambda value: str(value[0]["id"]))
        random.Random(2026).shuffle(records)
    if maximum is not None:
        positives = positives[:maximum]
    groups = {TACO_GROUPS.get(info["id"], info["id"]) for info, _, _ in positives}
    if proxy_val and len(groups) < 2:
        raise ValueError("proxy validation requires at least two usable TACO positive photos")
    for records in (positives, negatives):
        groups = list(dict.fromkeys(TACO_GROUPS.get(info["id"], info["id"]) for info, _, _ in records))
        validation_count = max(1, round(len(groups) * 0.2)) if proxy_val and len(groups) > 1 else 0
        validation_groups = set(groups[:validation_count])
        for info, views, focus in records:
            group = TACO_GROUPS.get(info["id"], info["id"])
            yield ("val" if group in validation_groups else "train"), info, views, focus


def taco_rows(stage, coco_path, root, cache, maximum, proxy_val, assignments):
    def fetch(record):
        _, info, _, _ = record
        file_name = info["file_name"]
        if root:
            return image_path(root, file_name), None
        flat = file_name.replace("/", "_")
        path = image_path(cache, flat)
        url = TACO_MIRROR + quote(flat, safe="")
        try:
            download(url, path, 50_000_000)
        except (OSError, ValueError) as error:
            return None, f"{file_name}: {error}"
        return path, url

    records = list(select_taco(coco_path, maximum, proxy_val))
    skipped = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        for record, (path, url) in zip(records, pool.map(fetch, records)):
            split, info, views, focus = record
            if path is None:
                skipped += 1
                print(f"Skipping unavailable TACO photo {url}", file=sys.stderr)
                continue
            try:
                photo, digest, _ = load_photo(path, info)
            except (OSError, ValueError) as error:
                skipped += 1
                print(f"Skipping unusable TACO photo {error}", file=sys.stderr)
                continue
            checked_split(assignments, ("sha256", digest), split, info["file_name"])
            group = TACO_GROUPS.get(info["id"], info["id"])
            for view, crop, masks in views:
                meta = {"source": "taco", "source_image": info["file_name"], "source_id": info["id"],
                        "sha256": digest, "capture_group": f"taco:{group}", "view": view,
                        "crop_xyxy": crop, "source_url": url or info.get("flickr_url"),
                        "original_url": info.get("flickr_url"), "license": info.get("license"),
                        "tags": [focus or TACO_TARGET]}
                yield save_view(stage, split, f"taco_{info['id']}_{view}", photo.crop(crop), masks, meta)
    if skipped:
        print(f"TACO source photos skipped: {skipped}", file=sys.stderr)


def build(args):
    out = args.out.resolve()
    if out.exists():
        raise ValueError(f"output already exists: {out}; choose a new directory")
    cache = (args.taco_cache or out.parent / ".taco-cache").resolve()
    if cache.is_relative_to(out):
        raise ValueError("choose a TACO cache outside the output directory")
    taco = args.taco_coco
    taco_root = (args.taco_root or taco.parent) if taco else None
    if args.taco:
        taco = cache / "annotations.json"
        download(TACO_ANNOTATIONS, taco, 10_000_000)
    out.parent.mkdir(parents=True, exist_ok=True)
    assignments = {}
    rows = []
    sources = {split: getattr(args, f"{split}_coco") for split in SPLITS}
    with TemporaryDirectory(prefix=f".{out.name}-", dir=out.parent) as temp:
        stage = Path(temp) / "dataset"
        for split in SPLITS:
            for kind in ("images", "labels"):
                (stage / kind / split).mkdir(parents=True)
            coco_path = sources[split]
            if coco_path:
                root = getattr(args, f"{split}_root") or coco_path.parent
                rows.extend(exact_rows(stage, split, coco_path, root, assignments))
        if taco:
            rows.extend(taco_rows(stage, taco, taco_root, cache, args.taco_max_images,
                                  args.taco_proxy_val, assignments))
        counts = Counter(row["split"] for row in rows)
        positives = Counter(row["split"] for row in rows if row["instances"])
        if (taco or args.train_coco) and not positives["train"]:
            raise ValueError("the training split needs a labeled positive image")
        if args.taco_proxy_val and not positives["val"]:
            raise ValueError("the TACO validation split needs a labeled positive image")
        yaml = f"path: {json.dumps(str(out), ensure_ascii=False)}\n"
        yaml += "".join(f"{split}: images/{split}\n" for split in SPLITS if counts[split])
        yaml += f"names:\n  0: {CLASS_NAME}\n"
        (stage / "data.yaml").write_text(yaml, encoding="utf-8")
        with (stage / "manifest.jsonl").open("w", encoding="utf-8") as manifest:
            for row in rows:
                manifest.write(json.dumps(row, ensure_ascii=False) + "\n")
        stage.rename(out)
    for split in SPLITS:
        if counts[split]:
            print(f"{split}: {positives[split]} positive frames, {counts[split] - positives[split]} negative frames")
    print(out / "data.yaml")


def main():
    try:
        build(parse_args())
    except (KeyError, OSError, ValueError) as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
