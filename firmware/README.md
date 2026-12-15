# Firmware — Mango Control Hub Rev F robot

One folder per microcontroller. Each PlatformIO project builds on its own.

| Folder | Board | Job | State (15 Dec 2026) |
|---|---|---|---|
| [`esp32_1_drive/`](esp32_1_drive/) | ESP32-S3 DevKitC-1 in hub socket **U19** (ESP32 #1) | Drivetrain: M1 left, M4 right, E-stop, motor enable; Xbox controller later | Bench test flashed. Wheels not yet confirmed turning (see below) |
| [`esp32_2_u20/`](esp32_2_u20/) | ESP32-S3 DevKitC-1 in hub socket **U20** (ESP32 #2) | SO-100 arm tools for when the arm ran from the hub | `arm_setup` flashed. Not in use now: the arm runs on the XIAO |
| [`xiao_arm/`](xiao_arm/) | Seeed XIAO ESP32-C3 on the kit servo board | Runs the SO-100 arm (6 × STS3215, 12 V) | Code lives with whoever changed the XIAO; add it here |

## Flash without installing anything (Chrome)
1. Plug the DevKit's **UART** USB port into the computer.
2. Open https://espressif.github.io/esptool-js/ in Chrome, click **Connect**, pick the port.
3. Flash address **0x0**, file = the `bin/*_factory.bin` in that board's folder, click **Program**.
4. Click **Disconnect**, then use **Console** at 115200 baud and type `help`.

## Build
PlatformIO with the pioarduino platform (Arduino-ESP32 3.x). From a project folder: `pio run`; the flashable image is `.pio/build/<env>/firmware.factory.bin`.

## Board facts the code depends on
Full details: Mango Control Hub Rev F Programmer Handoff (project docs).

- ESP32 #1: M1 PWM GPIO4, M4 PWM GPIO17 (20 kHz, 10-bit). Direction through MCP23017 **U33** at 0x20 on I2C SDA GPIO5 / SCL GPIO7 (M1 = bit 0, M4 = bit 3). Motor enable request GPIO47, E-stop OK GPIO19, nFAULT GPIO2, battery ÷6 on GPIO1. Encoders M1 A/B GPIO8/9, M4 A/B GPIO14/21.
- Motors only run when U28 (AND gate) sees both GPIO47 high **and** the E-stop loop on CN22 closed. Green LED D6 = drivers enabled.
- The board's 3.3 V (U10) comes from its 5 V. Feed a steady 5 V into **CN24** from a bench supply; the USB-C port J25 connector is unreliable.

## Open issues (15 Dec 2026)
- During the 14 Dec bench session the 5 V input sagged to about 2.4 V on and off. That collapses the 3.3 V rail, which explains no D6, no I2C devices and the E-stop reading open. Retest everything with a steady 5 V before treating any of these as hardware faults.
- Battery reading on GPIO1 reads about 0.2 V with 12 V present (separate fault).
- Temporary bench wiring on the board: jumper **CN25 + → CN22 pin 2** (E-stop bypass). Remove it once the E-stop is proven.
