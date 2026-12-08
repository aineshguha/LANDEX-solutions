# Bottle starter model

| File | Use |
| --- | --- |
| `bottle-starter.pt` | PyTorch checkpoint, trained at 416 px. Use it for laptop photo tests and further training. |
| `bottle-starter-320_ncnn_model/` | Static 320 px export with FP16 weights. Use the entire folder on the Raspberry Pi. |

Training started from the Ultralytics YOLO26n instance-segmentation checkpoint. The first run used 20 epochs on grouped, filtered TACO data. An eight-epoch fine-tune used 262 training frames, including 216 positive and 46 negative frames. This includes 28 reviewed CLICK photos. TACO's 79-frame proxy validation split guided checkpoint selection. Its broader labels limit what that validation can establish about water bottles. [Run the training recipe](../README.md#rebuild-the-starter-model) · [Upstream source](https://github.com/ultralytics/ultralytics/tree/v8.4.230) · [Upstream license](ULTRALYTICS-LICENSE.txt)

The 14 held-out web photos contain 10 labeled water bottles and seven photos of lookalikes without a target water bottle. They include intact and crushed bottles at several angles. Photo attribution is included in `../web_photos.zip` and is copied to the output directory when the web set is unpacked.

The median traced bottle covers 10.86% of a selected close-up TACO crop and 1.39% of a retained TACO full frame. Both train and proxy validation are included in those area statistics.

## Held-out web photo results

Each match requires mask intersection-over-union of at least 0.50. The photo checker and the scored test use the same source images. Both score cutoffs below are for comparison on this small set.

| Runtime | Score cutoff | Bottles matched | Extra masks | Negative photos flagged |
| --- | ---: | ---: | ---: | ---: |
| PyTorch 416 px | 0.50 | 8/10 | 3 | 3/7 |
| PyTorch 416 px | 0.85 | 2/10 | 0 | 0/7 |
| Pi NCNN 320 px | 0.50 | 8/10 | 2 | 2/7 |
| Pi NCNN 320 px | 0.85 | 1/10 | 0 | 0/7 |

At 0.50 the Pi export found all four crushed bottles in this set. It also marked a soap dispenser and a reusable metal bottle as targets. At 0.85 it missed all four crushed bottles. Even 0 false alarms in 7 independent negative scenes gives a one-sided 95% upper bound of about 35%. Collect and label scenes from both robot cameras for calibration and independent testing before using this model to pick.

## Raspberry Pi throughput

The exported model ran through a 20-second two-input photo replay on an Apple M4. The Pi 5 with both live cameras still needs its own throughput measurement. The supplied benchmark checks for at least 10 completed segmentation frames per second on each camera. [Pi 5 benchmark instructions](../README.md#check-10-fps-on-the-raspberry-pi-5)
