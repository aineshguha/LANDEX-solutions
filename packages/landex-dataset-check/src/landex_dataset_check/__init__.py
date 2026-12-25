"""Read-only checks for COCO polygon datasets. No model or image dependencies."""
import argparse
import json
import math
from pathlib import Path, PurePosixPath, PureWindowsPath

__version__ = "0.1.0"


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def audit(splits):
    """Return a JSON-compatible report for a mapping of split names to JSON paths.

    COCO IDs are local to each split. Optional capture_group strings identify
    related frames across splits. Images are never opened or modified.
    """
    issues, summaries, groups = [], {}, {}

    def issue(split, code, message):
        issues.append({"split": split, "code": code, "message": message})

    for split, filename in sorted(splits.items()):
        try:
            data = json.loads(Path(filename).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            issue(split, "input", str(error))
            continue
        if not isinstance(data, dict) or any(not isinstance(data.get(k), list)
                                               for k in ("images", "categories", "annotations")):
            issue(split, "schema", "Expected images, categories and annotations arrays")
            continue
        indexed = {}
        for kind in ("images", "categories", "annotations"):
            table = {}
            for row in data[kind]:
                if not isinstance(row, dict) or type(row.get("id")) is not int:
                    issue(split, "id", f"{kind}: each record needs an integer id")
                    continue
                if row["id"] in table:
                    issue(split, "duplicate_id", f"{kind}: duplicate id {row['id']}")
                table[row["id"]] = row
            indexed[kind] = table
        images, categories = indexed["images"], indexed["categories"]
        for image_id, image in images.items():
            name = image.get("file_name")
            if not isinstance(name, str) or not name or (
                PurePosixPath(name).is_absolute() or PureWindowsPath(name).drive
                or PureWindowsPath(name).root or ".." in name.replace("\\", "/").split("/")
            ):
                issue(split, "image_path", f"Image {image_id}: expected a relative path without traversal")
            if any(type(image.get(k)) is not int or image[k] <= 0 for k in ("width", "height")):
                issue(split, "dimensions", f"Image {image_id}: width and height must be positive integers")
            group = image.get("capture_group")
            if group is not None:
                if not isinstance(group, str) or not group.strip():
                    issue(split, "capture_group", f"Image {image_id}: capture_group must be a nonempty string")
                elif group in groups and groups[group] != split:
                    issue(split, "split_leakage", f"Capture group {group!r} also occurs in {groups[group]}")
                else:
                    groups[group] = split
        annotated = set()
        for annotation in indexed["annotations"].values():
            aid = annotation["id"]
            image_id, category_id = annotation.get("image_id"), annotation.get("category_id")
            if type(image_id) is not int or image_id not in images:
                issue(split, "image_reference", f"Annotation {aid}: missing image")
                continue
            annotated.add(image_id)
            if type(category_id) is not int or category_id not in categories:
                issue(split, "category_reference", f"Annotation {aid}: missing category")
            rings = annotation.get("segmentation")
            if not isinstance(rings, list) or not rings:
                issue(split, "segmentation", f"Annotation {aid}: expected polygons; RLE is not supported")
                continue
            image = images[image_id]
            for ring in rings:
                if (not isinstance(ring, list) or len(ring) < 6 or len(ring) % 2
                        or not all(number(v) for v in ring)):
                    issue(split, "polygon", f"Annotation {aid}: expected at least three finite x/y pairs")
                    continue
                points = list(zip(ring[::2], ring[1::2]))
                if all(type(image.get(k)) is int and image[k] > 0 for k in ("width", "height")):
                    if any(not (0 <= x <= image["width"] and 0 <= y <= image["height"]) for x, y in points):
                        issue(split, "polygon_bounds", f"Annotation {aid}: polygon extends beyond image")
                area = abs(sum(x*v-y*u for (x,y),(u,v) in zip(points, points[1:]+points[:1]))) / 2
                if len(set(points)) < 3 or area == 0:
                    issue(split, "polygon_area", f"Annotation {aid}: polygon has zero area")
        summaries[split] = {"images": len(images), "annotations": len(indexed["annotations"]),
                            "negative_images": len(set(images) - annotated)}
    return {"ok": not issues, "splits": summaries, "issues": issues}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", action="append", required=True, metavar="NAME=JSON")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    args = parser.parse_args(argv)
    splits = {}
    for value in args.split:
        name, sep, path = value.partition("=")
        if not sep or not name or not path or name in splits:
            parser.error("Each --split needs a unique NAME=JSON")
        splits[name] = path
    report = audit(splits)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("PASS" if report["ok"] else "FAIL")
        for issue in report["issues"]:
            print(f"{issue['split']}: {issue['code']}: {issue['message']}")
    return 0 if report["ok"] else 1
