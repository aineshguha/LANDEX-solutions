"""Unpack the scored CleanSweep web examples and write their COCO masks."""

import argparse
import hashlib
import json
from pathlib import Path
import sys
from zipfile import BadZipFile, ZipFile


MANIFEST = Path(__file__).with_name("web_set.json")
BUNDLE = Path(__file__).with_name("web_photos.zip")


def annotation_for(polygon, image_id, annotation_id):
    xs, ys = polygon[::2], polygon[1::2]
    points = list(zip(xs, ys))
    neighbors = points[1:] + points[:1]
    area = abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(points, neighbors))) / 2
    return {
        "id": annotation_id,
        "image_id": image_id,
        "category_id": 1,
        "iscrowd": 0,
        "bbox": [min(xs), min(ys), round(max(xs) - min(xs), 2), round(max(ys) - min(ys), 2)],
        "area": round(area, 2),
        "segmentation": [polygon],
    }


def prepare(output):
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    images_dir = output / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    with ZipFile(BUNDLE) as archive:
        credits = archive.read("ATTRIBUTION.md")
        for photo in manifest["images"]:
            name = photo["file_name"]
            if Path(name).name != name:
                raise ValueError(f"Expected a plain photo filename in the web set: {name}")
            payload = archive.read(name)
            if hashlib.sha256(payload).hexdigest() != photo["sha256"]:
                raise ValueError(f"Bundled photo differs from the annotated version: {name}")
            (images_dir / name).write_bytes(payload)

    coco = {
        "info": {"description": manifest["description"]},
        "licenses": [],
        "images": [],
        "annotations": [],
        "categories": [{"id": 1, "name": "plastic_water_bottle", "supercategory": "bottle"}],
    }
    license_ids = {}
    positives = 0
    for image_id, photo in enumerate(manifest["images"], start=1):
        name = photo["file_name"]
        license_name, license_url = photo["license"], photo["license_url"]
        if license_name not in license_ids:
            license_id = len(license_ids) + 1
            license_ids[license_name] = license_id
            coco["licenses"].append({"id": license_id, "name": license_name, "url": license_url})
        coco["images"].append(
            {
                "id": image_id,
                "file_name": f"images/{name}",
                "width": photo["width"],
                "height": photo["height"],
                "license": license_ids[license_name],
                "coco_url": photo["download_url"],
                "source_url": photo["source"],
                "group_id": name,
                "tags": photo["tags"],
            }
        )
        polygons = photo["instance_polygons"]
        positives += bool(polygons)
        for polygon in polygons:
            coco["annotations"].append(annotation_for(polygon, image_id, len(coco["annotations"]) + 1))
    labels = output / "annotations.json"
    labels.write_text(json.dumps(coco, indent=2) + "\n", encoding="utf-8")
    (output / "ATTRIBUTION.md").write_bytes(credits)
    negatives = len(coco["images"]) - positives
    print(f"{labels} ({positives} positive photos, {negatives} negatives, {len(coco['annotations'])} masks)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data/web_examples"))
    args = parser.parse_args()
    try:
        prepare(args.output)
    except (BadZipFile, KeyError, OSError, ValueError) as error:
        print(f"Failed to unpack the web challenge: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
