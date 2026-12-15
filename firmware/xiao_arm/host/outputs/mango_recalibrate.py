"""Recalibrate only the Mango SO-100 follower on COM4."""
from dataclasses import asdict
from datetime import datetime
import json
from pathlib import Path

from lerobot.robots.so_follower import SO100Follower, SO100FollowerConfig


def main():
    robot = SO100Follower(SO100FollowerConfig(port="COM4", id="mango_follower_v2"))
    try:
        robot.bus.connect()
        robot.bus.disable_torque(num_retry=5)
        previous = robot.bus.read_calibration()
        folder = Path(__file__).resolve().parent.parent / "work" / "calibration_backups"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = folder / f"mango_follower_before_calibration_{stamp}.json"
        backup.write_text(
            json.dumps({name: asdict(value) for name, value in previous.items()}, indent=2),
            encoding="utf-8",
        )
        print(f"Previous servo calibration backed up to {backup}", flush=True)
        robot.calibrate()
        if not robot.is_calibrated:
            raise RuntimeError("Calibration file and servo settings do not match.")
        print(f"Follower calibration verified on COM4: {robot.calibration_fpath}")
    finally:
        robot.bus.disconnect(disable_torque=True)


if __name__ == "__main__":
    main()
