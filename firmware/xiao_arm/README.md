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
