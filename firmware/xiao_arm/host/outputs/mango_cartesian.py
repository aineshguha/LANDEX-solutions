"""Local, unloaded Cartesian commissioning for the Mango SO-100 follower."""
import argparse
from itertools import product
import json
from pathlib import Path
from time import monotonic, sleep

import numpy as np

NAMES = ("shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll")
IDS = range(1, 6)
TICK = 2 * np.pi / 4096
# The nominal values are used only by the offline test. Hardware planning
# loads the calibrated bus readings captured at the physical reference pose.
REFERENCE_TICKS = np.full(5, 2047)
REFERENCE_FILE = Path(__file__).resolve().parent.parent / "work" / "mango_cartesian_reference.json"
MAX_TICKS = 96
MAX_MOVE_MM = 55
DEFAULT_RISE_MM = 50
WAYPOINT_TICKS = 16
HOLD_DRIFT_TICKS = 14
SETTLED_SPREAD_TICKS = 3
FINAL_TOLERANCE_MM = 6
WAYPOINT_TOLERANCE_TICKS = 12
CALIBRATION = (
    Path.home() / ".cache/huggingface/lerobot/calibration/robots/so_follower"
    / "mango_follower_v2.json"
)

# Joint geometry from TheRobotStudio SO-100 URDF (Apache-2.0), https://huggingface.co/buckets/lerobot/robot-urdfs/tree/so101/so100.urdf
# Distances are mm. The origin is moved to the shoulder-pan axis at joint height.
ORIGINS = (
    ((0, 0, 0), (3.14159, 0, 0)),
    ((-30.3992, -18.2778, -54.2), (-1.5708, 1.5692, 0)),
    ((-112.57, -28, 0), (0, 0, 4.71239)),
    ((-134.9, 5.2, 0), (0, 0, 1.57079)),
    ((0, -61.1, 18.1), (1.5708, 3.1902695, 3.14159)),
)
TOOL = np.array((-7.9, -0.218121, -98.1274))
MODEL_LOW = np.array((1.22014, 1.39467, 1.39626, 1.48353, 0.39774))
MODEL_HIGH = np.array((5.05986, 4.88692, 4.71239, 4.79965, 5.9828))


def rotation(axis, angle):
    vector = np.eye(3)[axis]
    x, y, z = vector
    skew = np.array(((0, -z, y), (z, 0, -x), (-y, x, 0)))
    return np.eye(3) + np.sin(angle) * skew + (1 - np.cos(angle)) * (skew @ skew)


LINKS = [
    (np.array(position), rotation(2, yaw) @ rotation(1, pitch) @ rotation(0, roll))
    for position, (roll, pitch, yaw) in ORIGINS
]


def chain(ticks, directions=(1, 1, 1, 1, 1)):
    base_rotation = np.eye(3)
    position = np.zeros(3)
    points = [position.copy()]
    for (offset, joint_rotation), tick, zero, direction in zip(
        LINKS, ticks, REFERENCE_TICKS, directions, strict=True
    ):
        position = position + base_rotation @ offset
        base_rotation = base_rotation @ joint_rotation @ rotation(2, np.pi + direction * (tick - zero) * TICK)
        points.append(position.copy())
    return np.vstack((points, position + base_rotation @ TOOL))


# Align model forward with the tool's planar bearing in the nominal calibration pose.
NEUTRAL_TOOL = chain(REFERENCE_TICKS)[-1]
BASE_YAW = np.arctan2(NEUTRAL_TOOL[1], NEUTRAL_TOOL[0])
ROBOT_AXES = rotation(2, -BASE_YAW)


def points(ticks, directions=(1, 1, 1, 1, 1)):
    return chain(ticks, directions) @ ROBOT_AXES.T


def check_model(current):
    nominal = points(current)
    print("Joint ticks:", current.tolist())
    print(f"Current model: elbow forward={nominal[3, 0]:.1f} mm, "
          f"tip forward={nominal[-1, 0]:.1f} mm, tip up={nominal[-1, 2]:.1f} mm")
    print("Measure from the shoulder-pan axis: forward distances are positive toward the robot front.")
    print("For tip up, use the height of the shoulder-pan pivot as zero. Below it is negative.")
    fields = input("Elbow forward, tip forward, tip up (three numbers in mm): ").split()
    if len(fields) != 3:
        raise RuntimeError("Enter three measurements separated by spaces.")
    measured = np.array([float(field) for field in fields])
    if not np.all(np.isfinite(measured)):
        raise RuntimeError("Measurements must be finite.")
    candidates = []
    for pitch_signs in product((1, -1), repeat=3):
        candidate = points(current, (1, *pitch_signs, 1))
        prediction = candidate[3, 0], candidate[-1, 0], candidate[-1, 2]
        error = float(np.sqrt(np.mean((np.asarray(prediction) - measured) ** 2)))
        candidates.append((error, pitch_signs, prediction))
    for error, signs, prediction in sorted(candidates)[:3]:
        print(f"Lift/elbow/wrist signs {signs}: elbow/tip-forward/tip-up "
              f"{np.round(prediction, 1).tolist()} mm, RMS error {error:.1f} mm")
    print("Diagnostic only. No directions changed and no motion commands sent.")


def solve(current, target, low, high):
    ticks = current.astype(float)
    for _ in range(90):
        tip = points(ticks)[-1]
        error = target - tip
        if np.linalg.norm(error) <= 0.8:
            return np.rint(ticks).astype(int)
        jacobian = np.column_stack([
            (points(ticks + column)[-1] - tip) / 3 for column in np.eye(5) * 3
        ])
        delta = jacobian.T @ np.linalg.solve(
            jacobian @ jacobian.T + np.eye(3) * 0.045**2, error
        )
        for fraction in (1.0, 0.5, 0.25, 0.1):
            candidate = np.clip(ticks + np.clip(delta, -30, 30) * fraction, low, high)
            if np.linalg.norm(target - points(candidate)[-1]) < np.linalg.norm(error):
                ticks = candidate
                break
        else:
            break
    raise RuntimeError("No nearby joint solution within the allowed travel. Try a smaller target.")


def coarse_clear(ticks):
    links = points(ticks)
    # Front-only bench envelope. The nearest bin wall was measured at 63.5 mm behind
    # the pan axis. These are centerlines with a 35 mm allowance, not collision meshes.
    # The floor is below the pan joint and deck. Positive Z is deliberately required
    # of the upper-arm pivot and every downstream joint and tool point.
    return bool(np.min(links[2:, 0]) >= -28 and np.min(links[2:, 2]) >= 12
                and links[-1, 0] >= 125 and links[-1, 2] >= 55)


def pan_clear(ticks, starting_ticks):
    # The bin's shape and cable clearances are unverified. For a manually
    # cleared pan trial, keep the gripper in front and restrict feedback on
    # the four holding joints. The operator checks the physical sweep.
    return bool(
        points(ticks)[-1, 0] > 0
        and np.max(np.abs(ticks[1:] - starting_ticks[1:])) <= 12
    )


def tucked_clear(ticks, starting_ticks):
    start = points(starting_ticks)
    proposed = points(ticks)
    return bool(
        proposed[-1, 0] >= 40
        and proposed[-1, 2] >= start[-1, 2] - 10
        and np.min(proposed[2:, 0]) >= min(-28, np.min(start[2:, 0])) - 8
        and np.min(proposed[2:, 2]) >= min(12, np.min(start[2:, 2])) - 10
    )


def plan(current, target, low, high, clearance=coarse_clear, max_move_mm=MAX_MOVE_MM,
         waypoint_ticks=WAYPOINT_TICKS, pair_lift=False):
    if not np.all(np.isfinite(target)):
        raise RuntimeError("Coordinates must be finite numbers.")
    if np.linalg.norm(target - points(current)[-1]) > max_move_mm:
        raise RuntimeError(f"The bench move is limited to {max_move_mm} mm from the current model position.")
    goal = solve(current, target, np.maximum(low, current - MAX_TICKS),
                 np.minimum(high, current + MAX_TICKS))
    if not np.any(goal != current):
        raise RuntimeError("The arm is already at that position within the solver tolerance.")

    # Move one joint at a time in short increments. Check each intermediate
    # joint vector, including the states between changes to different joints.
    cursor = current.copy()
    waypoints = []
    segments = int(np.ceil(np.max(np.abs(goal - current)) / waypoint_ticks))
    for fraction in np.linspace(0, 1, segments + 1)[1:]:
        row = np.rint(current + fraction * (goal - current)).astype(int)
        pending = np.flatnonzero(row != cursor).tolist()
        groups = []
        if pair_lift and 1 in pending and 2 in pending:
            groups.append((1, 2))
            pending.remove(1)
            pending.remove(2)
        groups.extend((index,) for index in pending)
        for group in groups:
            prior = cursor.copy()
            indices = list(group)
            cursor[indices] = row[indices]
            for fractions in product(np.linspace(0, 1, 5), repeat=len(group)):
                sample = prior.astype(float)
                sample[indices] += (cursor[indices] - prior[indices]) * fractions
                if not clearance(sample):
                    raise RuntimeError("Path leaves the front-only bench envelope.")
            waypoints.append((group[0] if len(group) == 1 else group, cursor.copy()))
    return goal, waypoints


def limits(calibration):
    low, high = [], []
    for index, name in enumerate(NAMES):
        entry = calibration[name]
        if entry["id"] != index + 1 or entry["drive_mode"] != 0:
            raise RuntimeError(f"Unexpected ID or drive direction for {name}.")
        low.append(max(entry["range_min"] + 20,
                       int(np.ceil(REFERENCE_TICKS[index] + (MODEL_LOW[index] - np.pi) / TICK))))
        high.append(min(entry["range_max"] - 20,
                        int(np.floor(REFERENCE_TICKS[index] + (MODEL_HIGH[index] - np.pi) / TICK))))
    return np.array(low), np.array(high)


class ServoBus:
    def __init__(self):
        from scservo_sdk import PortHandler, COMM_SUCCESS
        from scservo_sdk.sms_sts import sms_sts

        self.port = PortHandler("COM4")
        self.success = COMM_SUCCESS
        self.read_retries = 0
        self.servo = sms_sts(self.port)
        if not self.port.setBaudRate(1000000):
            self.port.closePort()
            raise RuntimeError("Could not open COM4 at 1 Mbps. Close other serial programs.")

    def check(self, label, result, status):
        if result != self.success or status:
            detail = self.servo.getTxRxResult(result).strip()
            raise RuntimeError(f"{label}: {detail} (communication={result}, servo status={status})")

    def read(self, method, servo_id, *args):
        sleep(0.004)
        value, result, status = method(servo_id, *args)
        if result in (-6, -7) and not status:
            self.read_retries += 1
            sleep(0.008)
            self.port.clearPort()
            value, result, status = method(servo_id, *args)
        self.check(f"Read ID {servo_id}", result, status)
        return int(value)

    def positions(self):
        return np.array([self.read(self.servo.ReadPos, servo_id) for servo_id in IDS])

    def byte(self, servo_id, address):
        return self.read(self.servo.read1ByteTxRx, servo_id, address)

    def word(self, servo_id, address):
        return self.read(self.servo.read2ByteTxRx, servo_id, address)

    def target(self, servo_id, ticks, speed=85, acceleration=10):
        sleep(0.004)
        self.check(f"Set ID {servo_id} target", *self.servo.WritePosEx(servo_id, int(ticks), speed, acceleration))
        if self.word(servo_id, 42) != ticks:
            raise RuntimeError(f"ID {servo_id} did not report the requested target.")

    def paired_target(self, indices, waypoint, actual, speed=85, acceleration=10, streaming=False,
                      speed_limits=None):
        group = self.servo.groupSyncWrite
        group.clearParam()
        try:
            distances = {index: abs(int(waypoint[index] - actual[index])) for index in indices}
            speeds = {index: speed if speed_limits is None else speed_limits[index] for index in indices}
            duration = max(distances[index] / speeds[index] for index in indices)
            for index in indices:
                joint_speed = speed if streaming else min(
                    speeds[index], max(15, round(distances[index] / duration)) if duration else 15
                )
                if not self.servo.SyncWritePosEx(index + 1, int(waypoint[index]), joint_speed, acceleration):
                    raise RuntimeError(f"Could not build the paired goal for ID {index + 1}.")
            sleep(0.004)
            self.check("Send paired goal", group.txPacket(), 0)
        finally:
            group.clearParam()
        if not streaming:
            for index in indices:
                if self.word(index + 1, 42) != waypoint[index]:
                    raise RuntimeError(f"ID {index + 1} did not report the paired target.")

    def torque(self, servo_id, state):
        sleep(0.004)
        self.check(f"Set ID {servo_id} torque", *self.servo.write1ByteTxRx(servo_id, 40, state))

    def prepare_stream(self, indices, speed, acceleration):
        for index in indices:
            servo_id = index + 1
            sleep(0.004)
            self.check(f"Set ID {servo_id} acceleration", *self.servo.write1ByteTxRx(servo_id, 41, int(acceleration[index])))
            sleep(0.004)
            self.check(f"Set ID {servo_id} speed", *self.servo.write2ByteTxRx(servo_id, 46, int(speed[index])))

    def stream_goal(self, indices, target):
        from scservo_sdk.group_sync_write import GroupSyncWrite

        packet = GroupSyncWrite(self.servo, 42, 2)
        for index in indices:
            ticks = int(target[index])
            if not packet.addParam(index + 1, [ticks & 255, ticks >> 8]):
                raise RuntimeError(f"Could not add ID {index + 1} to the streamed position packet.")
        sleep(0.004)
        self.check("Stream synchronized positions", packet.txPacket(), 0)

    def verify_calibration(self, calibration):
        for servo_id, name in zip(IDS, NAMES, strict=True):
            entry = calibration[name]
            raw_offset = self.word(servo_id, 31)
            offset = (raw_offset & 2047) * (-1 if raw_offset & 2048 else 1)
            if (offset, self.word(servo_id, 9), self.word(servo_id, 11)) != (
                entry["homing_offset"], entry["range_min"], entry["range_max"]
            ):
                raise RuntimeError(f"{name}: motor calibration differs from the saved file.")
            if self.byte(servo_id, 33) != 0:
                raise RuntimeError(f"{name}: motor is outside position mode.")
            if self.byte(servo_id, 40) != 0:
                raise RuntimeError(f"{name}: start with all five arm motors torque-off.")


def execute(bus, current, goal, waypoints, clearance=coarse_clear, hold_seconds=0.24, replan=None,
            shoulder_telemetry=False):
    active = []
    prior = current.copy()
    stage = "checking initial position"
    try:
        for servo_id, tick in zip(IDS, current, strict=True):
            stage = f"engaging {NAMES[servo_id - 1]} (ID {servo_id})"
            if np.max(np.abs(bus.positions() - current)) > 8:
                raise RuntimeError("A joint shifted during engagement. Motion stopped.")
            active.append(servo_id)
            bus.target(servo_id, tick)
            if bus.byte(servo_id, 40) == 0:
                bus.torque(servo_id, 1)

        stage = "checking that the arm holds its starting pose"
        hold_start = monotonic()
        next_report = 0.0
        settled_samples = []
        drift_limit = HOLD_DRIFT_TICKS if replan is not None else 8
        if hold_seconds >= 1:
            print(f"Holding the measured starting pose for {hold_seconds:g} seconds before motion.", flush=True)
        while monotonic() - hold_start < hold_seconds:
            actual = bus.positions()
            difference = actual - current
            worst = int(np.argmax(np.abs(difference)))
            if abs(difference[worst]) > drift_limit or not clearance(actual):
                raise RuntimeError(
                    f"The arm left its starting pose before the first waypoint. "
                    f"Biggest change: {NAMES[worst]} {difference[worst]:+d} ticks. "
                    f"Target ticks={current.tolist()}, measured ticks={actual.tolist()}."
                )
            elapsed = monotonic() - hold_start
            if elapsed >= hold_seconds - 1:
                settled_samples.append(actual)
            if hold_seconds >= 1 and elapsed >= next_report:
                print(f"Hold {elapsed:.1f} s: joint error ticks={difference.tolist()}", flush=True)
                next_report += 1
            sleep(0.06)
        if hold_seconds >= 1:
            if len(settled_samples) < 3 or np.max(np.ptp(settled_samples, axis=0)) > SETTLED_SPREAD_TICKS:
                raise RuntimeError("The arm was still drifting at the end of the hold. No waypoints were sent.")
            if replan is not None and np.any(actual != current):
                new_goal, new_waypoints = replan(actual)
                if np.max(np.abs(new_goal - goal)) > HOLD_DRIFT_TICKS:
                    raise RuntimeError("Settling changed the required joint targets too far from the preview.")
                goal, waypoints, prior = new_goal, new_waypoints, actual
                print(f"Replanned {len(waypoints)} steps from settled ticks {actual.tolist()}.", flush=True)
            print("Five-second hold passed. Starting the planned steps.", flush=True)

        for step, (index, waypoint) in enumerate(waypoints, 1):
            indices = index if isinstance(index, tuple) else (index,)
            joint_names = " + ".join(NAMES[i] for i in indices)
            stage = f"waypoint {step}/{len(waypoints)}, moving {joint_names}"
            actual = bus.positions()
            if np.max(np.abs(actual - prior)) > 12:
                raise RuntimeError("A joint moved away from the previous waypoint.")
            if len(indices) == 1:
                bus.target(index + 1, waypoint[index])
            else:
                bus.paired_target(indices, waypoint, actual)
            lower = np.minimum(prior, waypoint) - 12
            upper = np.maximum(prior, waypoint) + 12
            started = monotonic()
            deadline = started + (2.8 if shoulder_telemetry or len(indices) > 1 else 1.1)
            next_telemetry = 0.0
            best_error = int(np.max(np.abs(prior - waypoint)))
            last_progress = started
            while monotonic() < deadline:
                actual = bus.positions()
                if shoulder_telemetry and monotonic() >= next_telemetry:
                    voltage = bus.byte(2, 62) / 10
                    load = bus.word(2, 60)
                    current_raw = bus.word(2, 69)
                    active_goal = bus.word(2, 42)
                    active_torque = bus.byte(2, 40)
                    print(
                        f"Shoulder: time={monotonic() - started:.2f} s, position={actual[1]}, "
                        f"target={waypoint[1]}, servo_goal={active_goal}, torque={active_torque}, "
                        f"voltage={voltage:.1f} V, load_raw={load}, current_raw={current_raw}",
                        flush=True,
                    )
                    if active_goal != waypoint[1] or active_torque != 1:
                        raise RuntimeError("The shoulder did not retain its goal or torque during movement.")
                    next_telemetry = monotonic() + 0.20
                if np.any(actual < lower) or np.any(actual > upper) or not clearance(actual):
                    raise RuntimeError("Feedback left the planned travel corridor. Motion stopped.")
                if np.max(np.abs(actual - waypoint)) <= WAYPOINT_TOLERANCE_TICKS:
                    if shoulder_telemetry:
                        print(
                            f"Shoulder waypoint accepted: target={waypoint[index]}, "
                            f"measured={actual[index]}, error={actual[index] - waypoint[index]:+d} ticks."
                        )
                    break
                if shoulder_telemetry:
                    error = abs(int(actual[index] - waypoint[index]))
                    if error <= best_error - 2:
                        best_error = error
                        last_progress = monotonic()
                    if monotonic() - last_progress >= 0.9:
                        raise RuntimeError(
                            f"The shoulder stopped making progress at {actual[index]}, "
                            f"{error} ticks from target {waypoint[index]}."
                        )
                sleep(0.025)
            else:
                difference = actual - waypoint
                raise RuntimeError(
                    f"Waypoint did not settle. Target ticks={waypoint.tolist()}, "
                    f"measured ticks={actual.tolist()}, "
                    f"measured minus target={difference.tolist()}."
                )
            prior = waypoint
        stage = "checking the final position"
        expected_tip = points(goal)[-1]
        deadline = monotonic() + 1.1
        while monotonic() < deadline:
            actual = bus.positions()
            measured_tip = points(actual)[-1]
            if np.max(np.abs(actual - goal)) > 12 or not clearance(actual):
                raise RuntimeError("Final feedback left the planned travel corridor.")
            if np.linalg.norm(measured_tip - expected_tip) <= FINAL_TOLERANCE_MM:
                print("Measured joint ticks:", actual.tolist())
                print("Measured model tip (mm):", np.round(measured_tip, 1).tolist())
                return
            sleep(0.03)
        raise RuntimeError(
            f"The measured model tip did not settle within {FINAL_TOLERANCE_MM} mm of the IK goal: "
            f"{np.round(measured_tip, 1).tolist()}."
        )
    except (OSError, RuntimeError) as error:
        raise RuntimeError(f"While {stage}: {error}") from error
    finally:
        for servo_id in reversed(active):
            try:
                bus.torque(servo_id, 0)
                if bus.byte(servo_id, 40) != 0:
                    raise RuntimeError("Servo still reports torque enabled")
                print(f"ID {servo_id}: torque off confirmed.")
            except Exception as error:
                print(f"ID {servo_id} torque release could not be confirmed: {error}. Use the servo power switch.")


def main():
    global REFERENCE_TICKS
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--move", action="store_true", help="Allow motion after an interactive confirmation.")
    mode.add_argument("--test", action="store_true", help="Run the offline kinematics check.")
    mode.add_argument("--capture-reference", action="store_true", help="Save the current physical reference pose without moving.")
    mode.add_argument("--check-bus", action="store_true", help="Read all five arm joints repeatedly. No commands to move or enable torque.")
    mode.add_argument("--check-settings", action="store_true", help="Read shoulder and elbow settings without changing them.")
    mode.add_argument("--check-model", action="store_true", help="Compare measured elbow and tip positions to model predictions without moving.")
    parser.add_argument("--pan-trial", action="store_true", help="Test a visible sideways move with shoulder, elbow and wrist angles fixed.")
    parser.add_argument("--tucked-trial", action="store_true", help="Allow a manually cleared tucked pose for a short unloaded move.")
    parser.add_argument("--shoulder-trial", action="store_true", help="Isolate shoulder lift and print voltage and load while it moves.")
    parser.add_argument("--rise-mm", type=float, default=DEFAULT_RISE_MM, help="Default upward distance when the target prompt is left blank.")
    parser.add_argument("--paired-lift", action="store_true", help="Move shoulder and elbow together in tucked mode.")
    parser.add_argument("--hold-five", action="store_true", help="Verify a five-second stationary hold before running the planned move.")
    args = parser.parse_args()
    if sum((args.tucked_trial, args.pan_trial, args.shoulder_trial)) > 1:
        parser.error("Choose only one trial mode.")
    if not 0 < args.rise_mm <= MAX_MOVE_MM:
        parser.error(f"--rise-mm must be greater than zero and at most {MAX_MOVE_MM}.")
    if args.paired_lift and not args.tucked_trial:
        parser.error("--paired-lift requires --tucked-trial.")
    if args.test:
        initial = REFERENCE_TICKS.copy()
        expected = initial + np.array((28, -20, 8, 10, 0))
        target = points(expected)[-1]
        goal, trajectory = plan(initial, target, initial - 96, initial + 96)
        assert np.linalg.norm(points(goal)[-1] - target) < 1
        assert trajectory and np.array_equal(trajectory[-1][1], goal)
        for previous, (_, next_point) in zip(
            [initial] + [p for _, p in trajectory[:-1]], trajectory, strict=True
        ):
            assert np.count_nonzero(previous - next_point) == 1
        try:
            plan(initial, target + 500, initial - 96, initial + 96)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Far target should be rejected")
        print("Offline inverse kinematics, waypoint order and range rejection passed.")
        return

    if args.check_settings:
        bus = ServoBus()
        try:
            for joint, name in ((2, "shoulder_lift"), (3, "elbow_flex")):
                byte_fields = {
                    "P": 21, "I": 23, "D": 22, "deadband_cw": 26, "deadband_ccw": 27,
                    "torque": 40, "alarm_bits": 65, "temperature_C": 63,
                }
                word_fields = {"max_torque_raw": 16, "torque_limit_raw": 48}
                settings = {key: bus.byte(joint, reg) for key, reg in byte_fields.items()}
                settings.update({key: bus.word(joint, reg) for key, reg in word_fields.items()})
                print(f"ID {joint} ({name}): " + ", ".join(f"{key}={val}" for key, val in settings.items()))
            print("Read-only settings check complete.")
        finally:
            bus.port.closePort()
        return

    if args.check_bus:
        bus = ServoBus()
        try:
            for sample in range(1, 11):
                positions = bus.positions()
                torque = [bus.byte(servo_id, 40) for servo_id in IDS]
                print(f"{sample:02d}: positions={positions.tolist()}, torque={torque}")
                sleep(0.04)
            print(f"Read-only bus check complete. Retried reads: {bus.read_retries}.")
        finally:
            bus.port.closePort()
        return

    calibration = json.loads(CALIBRATION.read_text(encoding="utf-8"))
    arm_calibration = {name: calibration[name] for name in NAMES}
    if not args.capture_reference:
        if not REFERENCE_FILE.is_file():
            raise RuntimeError("No physical reference saved. Run with --capture-reference in the midpoint pose first.")
        reference = json.loads(REFERENCE_FILE.read_text(encoding="utf-8"))
        if reference["calibration"] != arm_calibration:
            raise RuntimeError("LeRobot calibration changed. Capture the physical midpoint again before planning.")
        REFERENCE_TICKS = np.asarray(reference["ticks"], dtype=int)
        if REFERENCE_TICKS.shape != (5,) or np.any(REFERENCE_TICKS < 0) or np.any(REFERENCE_TICKS > 4095):
            raise RuntimeError("The saved reference is invalid. Capture it again.")
    if not args.capture_reference:
        low, high = limits(calibration)
    bus = ServoBus()
    try:
        bus.verify_calibration(calibration)
        current = bus.positions()
        if args.check_model:
            check_model(current)
            return
        if args.capture_reference:
            sleep(0.25)
            second = bus.positions()
            if np.max(np.abs(second - current)) > 4:
                raise RuntimeError("The arm was moving during capture. Hold the reference pose still.")
            REFERENCE_TICKS = second
            low, high = limits(calibration)
            print("Measured physical midpoint ticks:", second.tolist())
            print("Model tip at reference (mm):", np.round(points(second)[-1], 1).tolist())
            outside = [
                f"{name}: {tick} (bench range {minimum}..{maximum})"
                for name, tick, minimum, maximum in zip(NAMES, second, low, high, strict=True)
                if tick < minimum or tick > maximum
            ]
            if outside:
                raise RuntimeError("The midpoint must be inside the calibrated bench limits: " + "; ".join(outside))
            REFERENCE_FILE.parent.mkdir(parents=True, exist_ok=True)
            temporary = REFERENCE_FILE.with_suffix(".tmp")
            temporary.write_text(
                json.dumps({"ticks": second.tolist(), "calibration": arm_calibration}, indent=2),
                encoding="utf-8",
            )
            temporary.replace(REFERENCE_FILE)
            print(f"Reference saved to {REFERENCE_FILE}. No motion commands sent.")
            return
        tip = points(current)[-1]
        print("Current joint ticks:", current.tolist())
        print("Physical midpoint reference ticks:", REFERENCE_TICKS.tolist())
        print("Current model tip (mm):", np.round(tip, 1).tolist())
        print("Axes: forward, left, up. Z=0 is the shoulder-pan joint height.")
        clearance = coarse_clear
        step_ticks = WAYPOINT_TICKS
        if args.pan_trial:
            clearance = lambda ticks: pan_clear(ticks, current)
        elif args.tucked_trial or args.shoulder_trial:
            clearance = lambda ticks: tucked_clear(ticks, current)
            step_ticks = 64 if args.shoulder_trial or args.paired_lift else 36
        problems = [
            f"{name} is at {tick}, outside the bench range {minimum}..{maximum}"
            for name, tick, minimum, maximum in zip(NAMES, current, low, high, strict=True)
            if tick < minimum or tick > maximum
        ]
        if not clearance(current):
            elbow_forward = points(current)[3, 0]
            if args.pan_trial:
                problems.append("the gripper must stay in front during the sideways trial")
            elif args.tucked_trial or args.shoulder_trial:
                problems.append("the gripper must start at least 40 mm in front of the pan axis")
            elif elbow_forward < -28:
                problems.append(f"the model elbow is {-elbow_forward:.1f} mm behind the pan axis; the bench limit is 28 mm behind")
            else:
                problems.append("the model arm or tool leaves the front-only clearance envelope")
        if problems:
            raise RuntimeError("Current pose rejected:\n  " + "\n  ".join(problems))
        if args.pan_trial:
            # A target produced by changing only pan separates sideways tracking
            # from the motion of the gravity-loaded shoulder and elbow.
            pan_pose = current.copy()
            pan_pose[0] += 80 if high[0] - current[0] >= current[0] - low[0] else -80
            if not low[0] <= pan_pose[0] <= high[0]:
                raise RuntimeError("Not enough base-pan travel for the sideways trial.")
            target = points(pan_pose)[-1]
            trial_low, trial_high = low.copy(), high.copy()
            trial_low[1:] = trial_high[1:] = current[1:]
            goal, waypoints = plan(current, target, trial_low, trial_high, clearance)
            print("Sideways trial: only shoulder pan changes. The other arm joints hold their starting angles.")
            print("Check the physical elbow, cables, gripper and bin through the entire sideways sweep.")
        elif args.shoulder_trial:
            print("Shoulder-only trial. The other four arm joints hold their starting angles.")
            trial_low, trial_high = current.copy(), current.copy()
            trial_low[1], trial_high[1] = low[1], high[1]
            candidates = []
            for delta in (-64, 64):
                pose = current.copy()
                pose[1] += delta
                if not low[1] <= pose[1] <= high[1]:
                    continue
                trial_target = points(pose)[-1]
                if trial_target[2] <= tip[2]:
                    continue
                try:
                    trial_goal, trial_path = plan(
                        current, trial_target, trial_low, trial_high, clearance, waypoint_ticks=step_ticks
                    )
                except RuntimeError:
                    continue
                candidates.append((trial_target, trial_goal, trial_path))
            if not candidates:
                raise RuntimeError("No permitted upward shoulder-only step from this pose.")
            target, goal, waypoints = max(candidates, key=lambda option: option[0][2])
        else:
            print(f"Enter a nearby absolute XYZ, or press Enter for a {args.rise_mm:g} mm upward trial.")
            raw = input("Target XYZ in mm: ").split()
            if raw and len(raw) != 3:
                raise RuntimeError("Enter three numbers separated by spaces.")
            target = np.array([float(v) for v in raw]) if raw else tip + (0, 0, args.rise_mm)
            goal, waypoints = plan(current, target, low, high, clearance, waypoint_ticks=step_ticks,
                                   pair_lift=args.paired_lift)
        print("Target XYZ (mm):", np.round(target, 1).tolist())
        print("Goal ticks:", dict(zip(NAMES, goal.tolist(), strict=True)))
        print("Position estimated by IK (mm):", np.round(points(goal)[-1], 1).tolist())
        kind = "steps (shoulder and elbow may move together)" if args.paired_lift else "short single-joint steps"
        print(f"{len(waypoints)} {kind}. ID 6 is untouched.")
        if args.hold_five:
            print("Five-second hold check before the first step. Keep hands clear during the hold.")
        for index, step in waypoints:
            indices = index if isinstance(index, tuple) else (index,)
            goals = " + ".join(f"{NAMES[i]} {step[i]}" for i in indices)
            print(f"  {goals} -> tip {np.round(points(step)[-1], 1).tolist()}")
        if not args.move:
            print("Preview complete. No motion commands sent.")
            return
        print("Confirm the model position and axes match the actual arm, the wrist and links")
        print("are clear, and a support can catch the arm when torque releases.")
        confirmation = (
            "PAN CLEAR" if args.pan_trial else "SHOULDER CLEAR" if args.shoulder_trial
            else "TUCKED CLEAR" if args.tucked_trial else "MOVE"
        )
        if input(f"Type {confirmation} to run this unloaded bench move: ") != confirmation:
            return
        if np.max(np.abs(bus.positions() - current)) > 4:
            raise RuntimeError("The arm moved after preview; start with a fresh plan.")
        replan = None
        if args.hold_five and not (args.pan_trial or args.shoulder_trial):
            def replan(settled):
                if np.any(settled < low) or np.any(settled > high):
                    raise RuntimeError("The settled pose is outside the calibrated bench limits.")
                return plan(settled, target, low, high, clearance, max_move_mm=65, waypoint_ticks=step_ticks,
                            pair_lift=args.paired_lift)
        execute(bus, current, goal, waypoints, clearance, hold_seconds=5 if args.hold_five else 0.24,
                replan=replan, shoulder_telemetry=args.shoulder_trial)
    finally:
        bus.port.closePort()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        raise SystemExit(f"Stopped: {error}") from None


