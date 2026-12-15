# ESP32 #1 (hub socket U19) — drivetrain

`drive_test`: bench test for the two drive motors (DFRobot FIT0186) on M1 (left, CN2) and M4 (right, CN5).
Wheels off the ground. Every run is capped at 60 %, ramps over 0.4 s and stops on its own.

Flash `bin/drive_test_factory.bin` at 0x0 (see ../README.md). Serial 115200, commands:

| Command | Does |
|---|---|
| `status` | E-stop, nFAULT, battery, expander, encoders, raw pin levels |
| `arm` / `disarm` | Motor enable request (GPIO47). Refuses if E-stop open, nFAULT low or U33 missing |
| `arm!` | Arm without the expander: motors run in their power-on direction only, reverse refused |
| `m1 <pct> [ms]`, `m4 <pct> [ms]`, `both <pct> [ms]` | Run a motor, −60..60 %, default 2000 ms, max 10000 ms |
| `stop` | Cut PWM now |
| `enc0`, `watch` | Zero / stream encoder counts |
| `i2c`, `i2cx`, `lines` | I2C scan; slow and swapped scan; check board pull-ups are powered |
| `estopoff` / `estopon`, `faultoff` / `faulton` | Bench-only: ignore the E-stop or nFAULT reading in software. The hardware gate U28 still needs the E-stop loop closed |
| `bat` | Battery reading |

Next: Xbox Wireless controller drive (BLE; controller firmware 5.15 or newer), then arm commands forwarded to the XIAO over J19 (GPIO40 TX / GPIO39 RX).
