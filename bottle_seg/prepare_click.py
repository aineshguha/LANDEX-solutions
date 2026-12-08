"""Download a reviewed training-only CLICK Trash subset and emit COCO polygons."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from io import RawIOBase
import json
from pathlib import Path
from struct import unpack
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile
from zlib import crc32, decompress

from .prepare import CLASS_NAME, polygon


RECORD = "https://doi.org/10.17632/htcvvz6fm2.1"
ARCHIVE = (
    "https://huggingface.co/datasets/manjt/click_trash_dataset/resolve/"
    "fb2b01640d90ca3d3f58c796c3dfcf1a50f2817a/data.zip"
)
ARCHIVE_BYTES = 5_571_902_652
ANNOTATIONS = "multi class/annotations/instances_train.json"

# Image number -> official annotation ID for the visible water bottle, or None for a reviewed negative.
# Keep one of the repeated views of the same bottle (for example 214 rather than 185 too).
REVIEWED = {
    214: 854, 243: 886, 244: None, 268: 923, 285: 944, 311: 979, 312: None,
    321: 991, 326: None, 423: 1148, 428: 1155, 438: 1163, 443: 1167, 510: 1269,
    566: 1387, 602: 1444, 604: None, 607: 1451, 648: 1504, 654: None, 675: 1541,
    709: None, 710: 1582, 746: None, 747: None, 751: None, 766: 1643, 1039: 436,
}


def byte_range(start, end):
    end = min(end, ARCHIVE_BYTES)
    if not 0 <= start < end <= ARCHIVE_BYTES or end - start > 40_000_000:
        raise ValueError(f"invalid archive byte range: {start}:{end}")
    expected = f"bytes {start}-{end - 1}/{ARCHIVE_BYTES}"
    request = Request(ARCHIVE, headers={"Range": f"bytes={start}-{end - 1}"})
    with urlopen(request, timeout=30) as response:
        if response.status != 206 or response.headers.get("Content-Range") != expected:
            raise ValueError("the CLICK mirror did not return the requested byte range")
        payload = response.read(end - start + 1)
    if len(payload) != end - start:
        raise ValueError("the CLICK mirror returned an incomplete byte range")
    return payload


class ArchiveTail(RawIOBase):
    """Expose the ZIP central directory to ZipFile without downloading its entries."""

    def __init__(self):
        self.start = ARCHIVE_BYTES - 2_000_000
        self.tail = byte_range(self.start, ARCHIVE_BYTES)
        self.position = 0

    def seek(self, offset, whence=0):
        self.position = (0, self.position, ARCHIVE_BYTES)[whence] + offset
        if self.position < 0:
            raise OSError("cannot seek before the ZIP file")
        return self.position

    def tell(self):
        return self.position

    def read(self, length=-1):
        if self.position < self.start:
            raise OSError("CLICK archive index extends beyond the downloaded tail")
        start = self.position - self.start
        payload = self.tail[start:] if length < 0 else self.tail[start:start + length]
        self.position += len(payload)
        return payload


def read_entry(entry):
    # One range per entry. The extra bytes cover the local ZIP header and filename.
    block = byte_range(entry.header_offset, entry.header_offset + entry.compress_size + 4096)
    signature, _, _, compression, _, _, _, _, _, name_length, extra_length = unpack("<4s5H3I2H", block[:30])
    if signature != b"PK\x03\x04":
        raise ValueError(f"invalid ZIP local header for {entry.filename}")
    start = 30 + name_length + extra_length
    payload = block[start:start + entry.compress_size]
    if compression == ZIP_DEFLATED:
        payload = decompress(payload, -15)
    elif compression != ZIP_STORED:
        raise ValueError(f"unsupported ZIP compression for {entry.filename}")
    if len(payload) != entry.file_size or crc32(payload) != entry.CRC:
        raise ValueError(f"ZIP checksum mismatch for {entry.filename}")
    return payload


def build(out):
    if out.exists():
        raise ValueError(f"output already exists: {out}; choose a new directory")
    out.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(ArchiveTail()) as archive:
        original = json.loads(read_entry(archive.getinfo(ANNOTATIONS)))
        image_records = {info["file_name"]: info for info in original["images"]}
        annotation_records = {label["id"]: label for label in original["annotations"]}
        bottle_category = next(category["id"] for category in original["categories"] if category["name"] == "Plastic Bottle")
        dataset = {"images": [], "annotations": [], "categories": [{"id": 1, "name": CLASS_NAME}],
                   "info": {"description": "Reviewed CLICK Trash training subset", "url": RECORD}}
        entries = []
        for number, target in REVIEWED.items():
            file_name = f"trash ({number}).jpg"
            info = image_records[file_name]
            dataset["images"].append({**info, "capture_group": f"click:{number}", "license": "CC BY 4.0",
                                      "source_url": RECORD, "tags": ["click"]})
            if target is not None:
                label = annotation_records[target]
                if label["image_id"] != info["id"] or label["category_id"] != bottle_category:
                    raise ValueError(f"unexpected original annotation for {file_name}")
                polygon(label, (info["width"], info["height"]))
                dataset["annotations"].append({**label, "category_id": 1})
            entries.append(archive.getinfo(f"images/train/{file_name}"))
        with TemporaryDirectory(prefix=".click-", dir=out.parent) as temp:
            stage = Path(temp) / "reviewed"
            stage.mkdir()
            with ThreadPoolExecutor(max_workers=6) as workers:
                for entry, payload in zip(entries, workers.map(read_entry, entries)):
                    (stage / Path(entry.filename).name).write_bytes(payload)
            (stage / "annotations.json").write_text(json.dumps(dataset, indent=2) + "\n", encoding="utf-8")
            stage.rename(out)
    positives = len(dataset["annotations"])
    print(f"CLICK train: {positives} positive frames, {len(REVIEWED) - positives} negative frames")
    print(out / "annotations.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New directory for COCO annotations and photos")
    try:
        build(parser.parse_args().out.resolve())
    except (KeyError, OSError, ValueError) as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
