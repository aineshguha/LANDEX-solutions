# ESP32 #2 (hub socket U20) — SO-100 arm tools

Written for when the arm was driven from the hub. The arm now runs on the XIAO (see ../xiao_arm), so this board has no job right now. **Don't connect J15 to the kit board while the XIAO is fitted**: both would drive the same servo line.

## arm_setup (PlatformIO, flashed)
Servo setup and test over the Feetech STS3215 bus at 1 Mbps. Finds the wiring by itself: kit servo board on J15 (GPIO8 TX / GPIO9 RX, either order) or the hub's own J45 path (GPIO35/36/37; U21 is damaged, so not usable). Detects whether the bus echoes.

Flash `arm_setup/bin/arm_setup_factory.bin` at 0x0. Commands: `port`, `scan`, `info`, `watch`, `torque <id> on/off`, `move <id> <pos>`, `dump <id>`, `help`. **Don't use `mid`**: it overwrites the LeRobot calibration stored on the servos.

## arm_teleop (not built)
Arm-only Xbox teleop. Copy `arm_teleop/main/*` into the `main` folder of https://github.com/ricardoquesada/esp-idf-arduino-bluepad32-template (clone with `--recursive`) and build env `esp32-s3-devkit-1`.
Controls: Menu held 1 s = enable, B = freeze, View held 2 s = torque off, sticks = joints (700 counts/s), LB/RB = wrist roll, LT/RT = gripper, Y = home, D-pad = speed.
