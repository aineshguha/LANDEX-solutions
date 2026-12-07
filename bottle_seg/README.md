# LANDEX water bottle segmentation

The model returns a separate pixel mask and confidence score for each plastic water bottle. Use the PyTorch checkpoint to test photos on a laptop and the 320-pixel NCNN export to check throughput on the Raspberry Pi 5. [Model documentation](https://docs.ultralytics.com/tasks/segment/) · [Raspberry Pi guide](https://docs.ultralytics.com/guides/raspberry-pi/)

## Set up

Run these commands from the repository root. Use Python 3.11 or 3.12 for a new environment. On Windows, create it with `py -3.11 -m venv bottle_seg\.venv` and activate it in PowerShell with `bottle_seg\.venv\Scripts\Activate.ps1`.

```sh
python3 -m venv bottle_seg/.venv
source bottle_seg/.venv/bin/activate
python -m pip install -r bottle_seg/requirements.txt
```

## Test photos in your browser

Unpack the 14 sample photos and run the starter model on them. Photo credits are in `bottle_seg/data/web_examples/ATTRIBUTION.md`.

```sh
python -m bottle_seg.web_data --output bottle_seg/data/web_examples
python -m bottle_seg.predict --model bottle_seg/models/bottle-starter.pt \
  --source bottle_seg/data/web_examples/images --output bottle_seg/bottle-results/web \
  --imgsz 416 --confidence 0.50
```

Open `bottle_seg/bottle-results/web/index.html` to compare each original and its mask overlay. The report lists images with zero detections and links to full-resolution mask PNGs. It also writes `predictions.json` with confidence scores and mask paths.

To try photos you found online, save them to a new folder and use its path as `--source`. You can use a single image path as well. Choose a fresh `--output` folder each run. Include crushed, upright, sideways, and partly hidden bottles, plus bottle-free scenes containing lookalikes. A no-detection result on a photo that contains a bottle is a **miss**. A mask on a glass bottle, soda can, soap container, or other lookalike is a **false positive**.

The `0.50` cutoff is for comparing the starter on photos. The starter learned from TACO's **Clear plastic bottle** category and a reviewed CLICK subset. Remaining TACO positives can include bottles that held other drinks. Use reviewed labels from both robot cameras to measure suitability for picking. [Starter results](models/README.md) · [Ultralytics model license terms](https://www.ultralytics.com/license)

Score that same run against the hand-traced masks. These photos are a quick check of the photo workflow and common errors.

```sh
python -m bottle_seg.prepare --test-coco bottle_seg/data/web_examples/annotations.json \
  --out bottle_seg/data/web_test
python -m bottle_seg.evaluate --model bottle_seg/models/bottle-starter.pt \
  --data bottle_seg/data/web_test --split test --imgsz 416 --confidence 0.50 \
  --output bottle_seg/data/web-test.json
```

## Rebuild the starter model

```sh
python -m bottle_seg.prepare --taco --taco-proxy-val --out bottle_seg/data/taco_proxy
python -m bottle_seg.train --data bottle_seg/data/taco_proxy/data.yaml \
  --device 0 --epochs 20 --imgsz 416 --batch 12 --name taco-proxy
python -m bottle_seg.prepare_click --out bottle_seg/data/click_reviewed
python -m bottle_seg.prepare --taco --taco-proxy-val \
  --train-coco bottle_seg/data/click_reviewed/annotations.json --out bottle_seg/data/click_plus_taco
python -m bottle_seg.train --data bottle_seg/data/click_plus_taco/data.yaml \
  --pretrained bottle_seg/runs/taco-proxy/weights/best.pt --device 0 \
  --epochs 8 --imgsz 416 --batch 12 --learning-rate 0.0005 --name bottle-starter
```

Use `--device mps` on an Apple Silicon Mac or `--device cpu` on a laptop without a supported GPU. The command prints the trained `best.pt` path at completion.

The builder takes the fine-grained **Clear plastic bottle** masks, selects larger full-frame masks, and makes closer crops from masks with enough original pixels. Each crop keeps the visible target masks. Reviewed repeat scenes stay together. The starter excludes known non-water positives and includes visually reviewed negatives with glass, cans, cartons, and cups. The prepared dataset includes polygon labels, a `data.yaml`, and a `manifest.jsonl` with source URLs, photo IDs, crop coordinates, and available license information. The image files download to a local cache and keep their source licenses. [TACO project](https://github.com/pedropro/TACO) · [Image mirror and licensing](https://huggingface.co/datasets/pictograph/taco)

The CLICK step downloads only 28 reviewed photos, including 19 positive scenes with polygon masks and 9 hard negatives. Many are close outdoor views on soil, grass, or pavement. The images and polygons come from Manjit Baishya's CLICK Trash Dataset v1 under CC BY 4.0. These photos enter training only. [CLICK source and license](https://data.mendeley.com/datasets/htcvvz6fm2/1)

## Build the dataset for the robot

Start with a few hundred distinct scenes recorded at the robot's working distances and camera heights. Use both cameras. Vary the surface, lighting, bottle brand, label, cap, condition, and angle. Get genuinely close views of flattened and crushed bottles, including end-on views. Keep around one in three training scenes bottle-free, including clear cups, glass, cans, soda bottles, soap bottles, plastic film, labels, and reflective objects.

Draw one polygon around each visible single-use plastic water bottle under the category `plastic_water_bottle`. Include the attached cap and label as part of the visible bottle. Skip ambiguous images during annotation. Review every image labeled as negative, including ones with other litter. Export each split as COCO polygons with one outline per bottle and all negative images present in `images` with zero target annotations.

Assign whole capture sessions to train, validation, or test before exporting. Keep paired camera frames, repeated shots of the same physical bottle, and near-duplicates in the same split. You can add a `capture_group` and `tags` array to each COCO image record. The builder checks for shared capture groups and identical image bytes across splits. Tags such as `crushed`, `sideways`, `c1`, and `c2` appear in test reports.

```sh
python -m bottle_seg.prepare --out bottle_seg/data/robot \
  --train-coco camera/train/annotations.json \
  --val-coco camera/val/annotations.json \
  --test-coco camera/test/annotations.json
python -m bottle_seg.train --data bottle_seg/data/robot/data.yaml --device 0 --name robot-v1
```

Paths in each COCO file are relative to that file's folder by default. Use `--train-root`, `--val-root`, or `--test-root` if the images live elsewhere. You can add `--taco` to include public examples in training. Compare against verified camera photos alone when deciding whether the extra TACO examples help.

## Measure false positives before picking

Choose the cutoff on verified validation scenes, then use that exact cutoff and input size on the untouched test scenes. This evaluation counts a correct detection when a predicted mask overlaps a labeled mask by at least 0.50 intersection-over-union. Extra predictions and misses are counted separately. The defaults require at least 95% validation precision, at least 50% recall, and zero observed false positives on negative validation images. Calibration returns no threshold when those criteria fail or when validation uses TACO's proxy labels.

```sh
python -m bottle_seg.evaluate --model bottle_seg/runs/robot-v1/weights/best.pt \
  --data bottle_seg/data/robot --split val --output bottle_seg/data/calibration.json
python -m bottle_seg.evaluate --model bottle_seg/runs/robot-v1/weights/best.pt \
  --data bottle_seg/data/robot --split test --calibration bottle_seg/data/calibration.json \
  --output bottle_seg/data/robot-test.json
```

Record the number of bottle-free test scenes along with the false-positive count. For example, zero false alarms in 100 independent negative scenes still gives a one-sided 95% upper bound of about 3%. Review false positives, add similar examples to training, and collect new held-out scenes for the next model. Keep the arm idle while checking the model on camera footage.

## Check 10 FPS on the Raspberry Pi 5

Use the 16 GB Pi 5 with its 64 GB SSD and both CSI cameras connected. Run this on 64-bit Raspberry Pi OS from the repository root. This runtime uses NCNN directly and does not need the laptop training environment. [Pi 5 specifications](https://www.raspberrypi.com/products/raspberry-pi-5/) · [Picamera2 manual](https://pip-assets.raspberrypi.com/categories/659-raspberry-pi-high-quality-camera/documents/RP-008156-DS-7-picamera2-manual.pdf)

```sh
sudo apt install python3-picamera2 python3-opencv python3-venv python3-yaml python3-pil
python3 -m venv --system-site-packages bottle_seg/.venv
source bottle_seg/.venv/bin/activate
python -m pip install ncnn==1.0.20261020
rpicam-hello --list-cameras
python -m bottle_seg.benchmark_pi --model bottle_seg/models/bottle-starter-320_ncnn_model \
  --cameras 0 1 --imgsz 320 --threads 4 --confidence 0.50 \
  --warmup 10 --seconds 120 --target-fps 10 --output bottle_seg/data/pi-fps.json
```

Use bottle and bottle-free views during the benchmark. The pass criterion is at least **10 completed segmentation frames per second on each camera** with both cameras running. The report also gives aggregate FPS. Capture, preprocessing, model inference, and mask generation count toward the elapsed time. For the final run, supply the validated `--calibration` JSON and omit `--confidence`. Replay mode checks the software path without the cameras.

To inspect saved photos on the Pi, use the same export with the photo checker.

```sh
python -m bottle_seg.predict --model bottle_seg/models/bottle-starter-320_ncnn_model \
  --backend direct-ncnn --threads 4 --source camera-photos --confidence 0.50 \
  --output bottle_seg/bottle-results/pi-photos
```

To export or change the input size, use the training computer. If 320 misses the speed target, compare 320 and 256 on the same labeled Pi validation set. Recalibrate the export and runtime you plan to use, then score that setup on the held-out test set.

```sh
python -m pip install ncnn==1.0.20261020 pnnx==20260526
python -m bottle_seg.export_pi --model bottle_seg/runs/robot-v1/weights/best.pt \
  --imgsz 320 --out bottle_seg/runs/robot-v1/robot-320_ncnn_model
python -m bottle_seg.evaluate --model bottle_seg/runs/robot-v1/robot-320_ncnn_model \
  --data bottle_seg/data/robot --split val --backend direct-ncnn --threads 4 \
  --output bottle_seg/data/pi-calibration.json
python -m bottle_seg.evaluate --model bottle_seg/runs/robot-v1/robot-320_ncnn_model \
  --data bottle_seg/data/robot --split test --backend direct-ncnn --threads 4 \
  --calibration bottle_seg/data/pi-calibration.json --output bottle_seg/data/pi-test.json
```
