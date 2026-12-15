# XIAO ESP32-C3 (on the kit servo board) — SO-100 arm

The XIAO runs the arm: 6 × Feetech STS3215 (12 V version), IDs 1–6, LeRobot calibration stored on the servos. 12 V into the kit board's barrel jack.

**The source code for what's on the XIAO isn't in this repo yet.** Whoever programmed it: add the project folder here.

Kit board facts: the XIAO's UART on D6 (GPIO21, TX) and D7 (GPIO20, RX) goes to the servo bus at 1,000,000 baud. Logic is 3.3 V.

## Planned link to the drivetrain board
One Xbox controller drives everything, so it pairs to ESP32 #1, which forwards arm commands to the XIAO:

| ESP32 #1 | XIAO | |
|---|---|---|
| J19 pin 3 (GPIO40, TX) | D2 (GPIO4, RX) | 3.3 V logic |
| J19 pin 4 (GPIO39, RX) | D3 (GPIO5, TX) | |
| J19 pin 1 (GND) | GND | Don't connect 5 V |

The XIAO code then needs a UART listener on D2/D3 that holds the arm still if packets stop for 500 ms.

## Windows arm demo over the kit board's USB adapter

The scripts in `host/outputs` run on a Windows PC and talk to the servo bus through the kit board's USB serial adapter on COM4. They provide pickup teaching and replay, Cartesian bench moves, and follower recalibration. Install NumPy and the Feetech `scservo_sdk` in the Python environment for replay. Run `mango_recalibrate.py` in a LeRobot environment to create the local `mango_follower_v2` calibration before teaching a route.

Run these commands from `firmware/xiao_arm` in PowerShell. Teaching saves the named route locally in `host/work`. Preview verifies the route and calibration without opening COM4.

```powershell
py -3.14 .\host\outputs\mango_pickup_demo.py --teach --route short --direct
py -3.14 .\host\outputs\mango_pickup_demo.py --preview --route short --direct --speed 10 --sprint --early-handoff
py -3.14 .\host\outputs\mango_pickup_demo.py --run --route short --direct --speed 10 --sprint --early-handoff
```

Keep the drive disabled and confirm the arm's sweep is clear before a powered replay.
