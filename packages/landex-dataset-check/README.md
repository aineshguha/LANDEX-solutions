# landex-dataset-check

A small, read-only COCO polygon dataset checker for robotics and computer vision.
Python 3.10+; no runtime dependencies, model weights, network calls or image decoding.
Status: initial version, not yet published to PyPI.

## Try it from this repository

```sh
python -m pip install ./packages/landex-dataset-check
landex-dataset-check --split train=dataset/train/annotations.json --split val=dataset/val/annotations.json --json
```

Exit status is 0 for a passing audit, 1 for dataset problems and 2 for command usage errors.
The JSON report has `ok`, `splits` (image, annotation and negative-image counts),
and `issues` (split, code and message). Files are never changed.

## Checks

- Integer record IDs, duplicate IDs, image and category references.
- Positive image dimensions and relative image paths without traversal.
- Finite polygon coordinates, image bounds and nonzero polygon area.
- Capture groups appearing in more than one split. Put the same nonempty
  `capture_group` string on related COCO image records, such as stereo frames
  or repeated views from the same recording session.

COCO IDs are local to each split. Matching IDs or filenames alone do not prove
leakage. Without capture_group metadata this version cannot detect related images.
It does not read image bytes, detect near duplicates, inspect actual image sizes,
validate RLE masks, detect polygon self-intersections, or assess label correctness.
Multiple polygon rings are supported; RLE is reported as unsupported.

## Python API

```python
from landex_dataset_check import audit
report = audit({"train": "train.json", "val": "val.json"})
assert report["ok"], report["issues"]
```

## Develop

```sh
python -m pip install -e ./packages/landex-dataset-check
python -m unittest discover -s packages/landex-dataset-check/tests
python -m pip install build twine
python -m build packages/landex-dataset-check
python -m twine check packages/landex-dataset-check/dist/*
```

## First release and adoption

1. Review this initial scope and the package-only MIT license. It does not license
   the rest of LANDEX, its models or datasets.
2. Test on a real LANDEX annotation export and at least one independent dataset.
3. Confirm the package name is available and configure a PyPI publisher account.
4. Upload a reviewed release to TestPyPI first, test installation in a fresh environment,
   then publish to PyPI. No automatic publishing workflow is enabled here.
5. Use it in LANDEX's actual dataset workflow; write a short reproducible example.
6. Ask a few robotics or vision developers for feedback through channels you normally
   use. Address their issues before promoting more broadly.
7. Track registry-reported monthly downloads alongside real usage and feedback.
   Downloads are not unique users; reaching 200,000/month is not guaranteed.

Suggested next features should follow user needs: image-byte duplicate checks,
optional image dimension verification, then YOLO labels. Do not create artificial
installs or unnecessary dependencies to increase counts.

References: [COCO format](https://cocodataset.org/#format-data),
[Python packaging guide](https://packaging.python.org/en/latest/tutorials/packaging-projects/).
