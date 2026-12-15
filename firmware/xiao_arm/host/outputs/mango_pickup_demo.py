"""Teach and replay one fixed-location Mango pickup over the direct COM4 servo bus."""
import argparse
import json
import re
from pathlib import Path
from time import monotonic, sleep

import numpy as np

from mango_cartesian import CALIBRATION, NAMES, ServoBus

JOINTS = (*NAMES, "gripper")
ROUTE = Path(__file__).resolve().parent.parent / "work" / "mango_pickup_route.json"
DRAFT = ROUTE.with_name("mango_pickup_draft.json")
PHASES = (
    ("start", "Arm at a supported, clear starting pose, fingers open."),
    ("above_pickup", "Tool above the lightweight object on the 6-inch mark, fingers open."),
    ("at_pickup", "Fingers around the object, still open enough to clear it."),
    ("grasp", "Same arm pose. Close only the fingers to the intended gripping position."),
    ("lift_clear", "Lift the empty gripper through the pickup path; keep the same finger position."),
    ("above_bin", "Teach the clear rearward turn, then stop above the inside of the bin, above its rim."),
    ("release", "Same arm pose above the bin. Open only the fingers."),
    ("park", "Teach a clear unloaded retreat to a supported rest pose. Leave the fingers open."),
)
HOLD_DRIFT_TICKS = 12
# In motor ID order. The shoulder and elbow get additional allowance
# for the position error seen when holding and lifting against gravity.
ARRIVAL_TOLERANCE = np.array((30, 45, 50, 30, 30, 30))
TIGHT_GRIP_TOLERANCE_TICKS = 45
MAX_GRIP_EXTRA_TICKS = 136
DEFAULT_ROUTE_GRIP = {"short": 120}
QUIET_TICKS = 8
ARM_MARGIN = 12
TRACKING_TICKS = 24
SETTLE_SECONDS = 0.16
SETTLE_TICKS = 5
HANDOFF_LEAD_TICKS = 12
APPROACH_HANDOFF_LEAD_TICKS = 84
PHASE_HANDOFF_LEAD_TICKS = 12
TRAVEL_PHASE_HANDOFFS = {("above_pickup", "at_pickup"), ("lift_clear", "above_bin")}
START_WINDOW = np.array((120, 180, 180, 280, 120))
TRAVEL_PHASES = {"above_pickup", "lift_clear", "above_bin", "park"}
SMOOTH_PHASES = TRAVEL_PHASES | {"at_pickup"}


class PickupBus(ServoBus):
    def __init__(self):
        super().__init__()
        self.position_group = None

    def positions_one_by_one(self):
        return np.array([self.read(self.servo.ReadPos, joint) for joint in range(1, 7)])

    def grouped_positions(self, group):
        if group.txRxPacket() != self.success:
            return None
        values = []
        for joint in range(1, 7):
            available, status = group.isAvailable(joint, 56, 2)
            if not available:
                return None
            self.check(f"Position feedback ID {joint}", self.success, status)
            values.append(self.servo.scs_tohost(group.getData(joint, 56, 2), 15))
        return np.array(values)

    def try_fast_feedback(self):
        from scservo_sdk.group_sync_read import GroupSyncRead

        group = GroupSyncRead(self.servo, 56, 2)
        for joint in range(1, 7):
            group.addParam(joint)
        started = monotonic()
        reference = self.positions_one_by_one()
        separate_time = monotonic() - started
        started = monotonic()
        first = self.grouped_positions(group)
        second = self.grouped_positions(group)
        elapsed = (monotonic() - started) / 2
        if (first is not None and second is not None and elapsed < separate_time
                and np.max(np.abs(first - reference)) <= 4
                and np.max(np.abs(second - reference)) <= 4):
            self.position_group = group
            print(f"Fast feedback: {elapsed * 1000:.0f} ms for six joints (was {separate_time * 1000:.0f} ms).")
        else:
            self.port.clearPort()
            print("Using individual feedback reads on this adapter.")

    def pickup_positions(self):
        if self.position_group is not None:
            result = self.grouped_positions(self.position_group)
            if result is not None:
                return result
            self.position_group = None
            self.port.clearPort()
            print("Group feedback was incomplete. Switched to individual reads.", flush=True)
        return self.positions_one_by_one()

    def release_group(self, joints):
        from scservo_sdk.group_sync_write import GroupSyncWrite

        packet = GroupSyncWrite(self.servo, 40, 1)
        for joint in joints:
            if not packet.addParam(joint, [0]):
                return False
        return packet.txPacket() == self.success


def read_positions(bus):
    return bus.pickup_positions()


def verify_bus(bus, calibration):
    bus.verify_calibration(calibration)
    entry = calibration["gripper"]
    raw = bus.word(6, 31)
    offset = (raw & 2047) * (-1 if raw & 2048 else 1)
    if (
        entry["id"] != 6
        or entry["drive_mode"] != 0
        or (offset, bus.word(6, 9), bus.word(6, 11))
        != (entry["homing_offset"], entry["range_min"], entry["range_max"])
        or bus.byte(6, 33) != 0
        or bus.byte(6, 40) != 0
    ):
        raise RuntimeError("Gripper needs matching calibration, position mode and torque off.")


def stable_positions(bus):
    first = read_positions(bus)
    sleep(0.18)
    second = read_positions(bus)
    if np.max(np.abs(first - second)) > 4:
        raise RuntimeError("The arm was moving during the read. Let it rest and try again.")
    return second


def bounds(calibration):
    lower, upper = [], []
    for name in JOINTS:
        margin = 0 if name == "gripper" else ARM_MARGIN
        lower.append(calibration[name]["range_min"] + margin)
        upper.append(calibration[name]["range_max"] - margin)
    return np.array(lower), np.array(upper)


def validate_pose(ticks, lower, upper):
    if ticks.shape != (6,) or np.any(ticks < lower) or np.any(ticks > upper):
        violations = [
            f"{name}={value} (allowed {lo}..{hi})"
            for name, value, lo, hi in zip(JOINTS, ticks, lower, upper, strict=True)
            if not lo <= value <= hi
        ] if ticks.shape == (6,) else ["expected six encoder readings"]
        raise RuntimeError("Pose outside calibrated limits: " + ", ".join(violations))


def segment(previous, sampled, phase, marked, coordinated=False):
    """Save a physical endpoint and subdivide its transition for replay."""
    delta = sampled - previous
    arm_indices = np.flatnonzero(np.abs(delta[:5]) > QUIET_TICKS).tolist()
    finger_step = marked and phase in ("grasp", "release")
    adjust_pickup = marked and phase == "at_pickup" and abs(delta[5]) > QUIET_TICKS
    if finger_step:
        if arm_indices or abs(delta[5]) <= QUIET_TICKS:
            raise RuntimeError("At grasp/release, change only the gripper and keep the arm still.")
        indices = [5]
    else:
        if abs(delta[5]) > QUIET_TICKS and not adjust_pickup:
            raise RuntimeError("Keep the gripper still outside grasp/release.")
        indices = arm_indices
    goal = previous.copy()
    goal[indices] = sampled[indices]
    if not indices and not adjust_pickup:
        return goal, []
    if finger_step:
        return goal, [(indices, goal.copy())]
    if coordinated and phase in SMOOTH_PHASES:
        transition = [(indices, goal.copy())] if indices else []
        if adjust_pickup:
            goal[5] = sampled[5]
            transition.append(([5], goal.copy()))
        return goal, transition
    if phase in TRAVEL_PHASES and 1 <= len(indices) <= 2:
        # The generated subdivisions describe the same joint-space line.
        # Send one profiled move to the actual taught endpoint instead.
        return goal, [(indices, goal.copy())]

    # Interleave body joint changes so the replay stays close to the joint-
    # space line between taught poses. Adjacent captures should follow the
    # operator's actual clearance route. Never use a shortcut around the bin.
    max_step = np.array((240, 100, 100, 100, 100, 120))
    count = int(np.max(np.ceil(np.abs(goal - previous) / max_step)))
    cursor = previous.copy()
    replay_steps = []
    for step in range(1, count + 1):
        target = np.rint(previous + (goal - previous) * step / count).astype(int)
        changed = np.flatnonzero(target != cursor).tolist()
        for start in range(0, len(changed), 2):
            pair = changed[start:start + 2]
            cursor[pair] = target[pair]
            replay_steps.append((pair, cursor.copy()))
    if adjust_pickup:
        goal[5] = sampled[5]
        replay_steps.append(([5], goal.copy()))
    return goal, replay_steps


def build_route(records, calibration, coordinated=False):
    marked_phases = [item["phase"] for item in records if item["marked"]]
    if marked_phases != [phase for phase, _ in PHASES]:
        raise RuntimeError("The taught route is missing phases or has them out of order.")
    lower, upper = bounds(calibration)
    start = np.array(records[0]["ticks"], dtype=int)
    validate_pose(start, lower, upper)
    previous = start
    steps = []
    phase_has_motion = False
    for item in records[1:]:
        sampled = np.array(item["ticks"], dtype=int)
        validate_pose(sampled, lower, upper)
        goal, transition = segment(previous, sampled, item["phase"], item["marked"], coordinated)
        if transition:
            for index, (joints, target) in enumerate(transition):
                last = item["marked"] and index == len(transition) - 1
                steps.append((item["phase"], last, joints, target))
            previous = goal
            phase_has_motion = True
        elif item["marked"] and phase_has_motion:
            last_phase, _, last_indices, last_goal = steps[-1]
            steps[-1] = (last_phase, True, last_indices, last_goal)
        if item["marked"]:
            if not phase_has_motion:
                raise RuntimeError(f"No motion was taught for {item['phase']}.")
            phase_has_motion = False
    return start, steps


def save_teaching(path, records, calibration):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"calibration": calibration, "poses": records}, indent=2), encoding="utf-8")
    temporary.replace(path)


def teach(bus, calibration, route_path=ROUTE):
    lower, upper = bounds(calibration)
    print("Torque stays off in teach mode. Support the arm before moving it by hand.")
    print("Use the object to set pickup and grasp poses. Remove it before teaching the transfer.")
    print("Commands: Enter saves this named pose; A adds an intermediate; U removes the last")
    print("pose in this stage; Q quits without saving. Each teaching session starts fresh.")
    print("Add intermediate captures along the actual clearance path, especially around the bin.")
    records = []
    for phase, instructions in PHASES:
        checkpoint = len(records)
        print(f"\n{phase}: {instructions}")
        while True:
            cue = "Enter to capture, A intermediate, U undo, Q quit: "
            command = input(cue).strip().lower()
            if command == "q":
                return
            if command == "u":
                if len(records) > checkpoint:
                    records.pop()
                    print("Removed the last intermediate pose.")
                else:
                    print("No intermediate pose in this stage.")
                continue
            if command not in ("", "a") or (command == "a" and phase in ("start", "grasp", "release")):
                print("Use Enter here to capture the named pose.")
                continue
            try:
                sampled = stable_positions(bus)
                validate_pose(sampled, lower, upper)
                if records:
                    previous = np.array(records[-1]["applied_ticks"])
                    applied, transition = segment(previous, sampled, phase, command == "")
                    if command == "" and len(records) == checkpoint and not transition:
                        raise RuntimeError("This stage needs a distinct pose. See the instruction above.")
                else:
                    applied = sampled
            except RuntimeError as error:
                print(f"Pose not saved: {error}")
                if "outside calibrated limits" in str(error):
                    print("The stored limit applies even during teaching. Use a different pose or recalibrate that range.")
                else:
                    print("At at_pickup you may adjust the fingers. At grasp/release, move only the fingers.")
                continue
            records.append({
                "phase": phase, "marked": command == "", "ticks": sampled.tolist(),
                "applied_ticks": applied.tolist(),
            })
            print(f"Saved {phase}{' intermediate' if command else ''}: {sampled.tolist()}")
            if command == "":
                break
    build_route(records, calibration)
    save_teaching(route_path, records, calibration)
    print(f"Route saved to {route_path}. No motion commands sent.")


def wait_for_step(bus, previous, target, indices, tolerance, stage="", nominal_voltage=None,
                  settle_seconds=SETTLE_SECONDS, settle_axes=None, handoff_direction=None,
                  next_phase=None):
    distance = max(abs(int(target[index] - previous[index])) for index in indices)
    deadline = monotonic() + 2.0 + distance / 70
    best = float("inf")
    progress = monotonic()
    settled_from = None
    settled_at = None
    low = np.minimum(previous, target) - TRACKING_TICKS
    high = np.maximum(previous, target) + TRACKING_TICKS
    next_voltage_check = monotonic()
    low_voltage_samples = 0
    lead_ticks = APPROACH_HANDOFF_LEAD_TICKS if stage == "above_pickup" else HANDOFF_LEAD_TICKS
    if next_phase is not None:
        lead_ticks = PHASE_HANDOFF_LEAD_TICKS
    while monotonic() < deadline:
        actual = read_positions(bus)
        if nominal_voltage is not None and monotonic() >= next_voltage_check:
            voltage = min(bus.byte(2, 62), bus.byte(3, 62))
            low_voltage_samples = low_voltage_samples + 1 if voltage <= nominal_voltage - 8 else 0
            next_voltage_check = monotonic() + 0.2
            if low_voltage_samples >= 2:
                raise RuntimeError(f"Servo supply fell from {nominal_voltage / 10:.1f} to {voltage / 10:.1f} V.")
        if np.any(actual < low) or np.any(actual > high):
            raise RuntimeError(f"Feedback left the taught joint corridor: {actual.tolist()}.")
        offsets = np.abs(actual - target)
        error = int(np.max(np.maximum(offsets - tolerance, 0)))
        if handoff_direction is not None:
            lead = np.where((target - actual) * handoff_direction > 0, lead_ticks, 0)
            if np.any(offsets > tolerance) and np.all(offsets <= tolerance + lead):
                label = f"{stage} to {next_phase}: phase handoff" if next_phase else f"{stage}: early handoff"
                print(f"{label}, error ticks={(actual - target).tolist()}.", flush=True)
                return actual
        # Reaching the tolerance band proves progress for any joint that
        # started outside it. Do not also require half of its original move.
        if np.all(offsets <= tolerance):
            if settle_axes == ():
                return actual
            else:
                sample = actual if settle_axes is None else actual[list(settle_axes)]
                if settled_from is None or np.max(np.abs(sample - settled_from)) > SETTLE_TICKS:
                    settled_at = monotonic()
                    settled_from = sample.copy()
                elif monotonic() - settled_at >= settle_seconds:
                    if np.any(offsets > HOLD_DRIFT_TICKS):
                        print(f"{stage}: settled with joint error ticks={(actual - target).tolist()}.", flush=True)
                    return actual
        else:
            settled_from = None
            settled_at = None
        if error <= best - 3:
            best, progress = error, monotonic()
        if monotonic() - progress >= 1.2:
            reason = "Arm did not settle inside the tolerance band" if settled_from is not None else "Arm stopped short"
            raise RuntimeError(f"{reason}. Requested={target.tolist()}, measured={actual.tolist()}.")
        sleep(min(0.04, settle_seconds))
    raise RuntimeError(f"Waypoint timed out. Requested={target.tolist()}, measured={actual.tolist()}.")


def tighten_grip(start, steps, calibration, extra):
    if extra == 0:
        return steps
    previous = start
    adjusted = []
    tighter = None
    entry = calibration["gripper"]
    for phase, marked, indices, goal in steps:
        if phase == "release":
            tighter = None
        if tighter is not None:
            goal = goal.copy()
            goal[5] = tighter
        if phase == "grasp":
            direction = int(np.sign(goal[5] - previous[5]))
            if not direction:
                raise RuntimeError("The taught grasp does not establish a closing direction.")
            tighter = int(goal[5]) + direction * extra
            if not entry["range_min"] + 12 <= tighter <= entry["range_max"] - 12:
                raise RuntimeError("The extra close would exceed the gripper's calibrated travel margin.")
            goal = goal.copy()
            goal[5] = tighter
        adjusted.append((phase, marked, indices, goal))
        previous = goal
    return adjusted


def approach_start(current, start, calibration, coordinated=False):
    lower, upper = bounds(calibration)
    validate_pose(current, lower, upper)
    difference = np.abs(current[:5] - start[:5])
    if np.any(difference > START_WINDOW):
        names = [name for name, delta, limit in zip(NAMES, difference, START_WINDOW, strict=True)
                 if delta > limit]
        raise RuntimeError("Too far from the taught start: " + ", ".join(names) + ".")

    arm_start = start.copy()
    arm_start[5] = current[5]
    if coordinated:
        joints = np.flatnonzero(np.abs(current[:5] - start[:5]) > QUIET_TICKS).tolist()
        if abs(int(current[5] - start[5])) > ARRIVAL_TOLERANCE[5]:
            joints.append(5)
        if not joints:
            return []
        parked = current.copy()
        parked[joints] = start[joints]
        stage = "setup_open_claw" if joints == [5] else "setup_return_to_start"
        return [(stage, False, joints, parked)]
    parked, transition = segment(current, arm_start, "setup_return_to_start", False)
    setup = [("setup_return_to_start", False, joints, goal) for joints, goal in transition]
    if abs(int(parked[5] - start[5])) > ARRIVAL_TOLERANCE[5]:
        opened = parked.copy()
        opened[5] = start[5]
        setup.append(("setup_open_claw", False, [5], opened))
    return setup


def grip_check_pose(bus, lifted_goal, tolerance):
    actual = read_positions(bus)
    error = actual - lifted_goal
    if np.any(np.abs(error) > tolerance):
        raise RuntimeError(
            f"The arm drifted outside the lift tolerance while waiting for grip confirmation. "
            f"Joint error ticks={error.tolist()}."
        )
    return actual


def confirm_transfer(bus, lifted_goal, tolerance=ARRIVAL_TOLERANCE):
    import msvcrt

    print("Check from outside the arm's path that the object is held.", flush=True)
    while msvcrt.kbhit():
        msvcrt.getwch()
    print("Press Y within 30 seconds to proceed to the bin, or N to stop.", flush=True)
    deadline = monotonic() + 30
    while monotonic() < deadline:
        grip_check_pose(bus, lifted_goal, tolerance)
        while msvcrt.kbhit():
            key = msvcrt.getwch().lower()
            if key in ("\x00", "\xe0"):
                msvcrt.getwch()
            elif key == "y":
                actual = grip_check_pose(bus, lifted_goal, tolerance)
                print(f"Grip confirmed. Continuing from measured ticks {actual.tolist()}.", flush=True)
                return actual
            elif key in ("n", "\x1b"):
                raise RuntimeError("Grip was not confirmed. Transfer skipped.")
            elif key == "\x03":
                raise KeyboardInterrupt
        sleep(0.05)
    raise RuntimeError("Grip confirmation timed out. Transfer skipped.")


def step_tolerance(tight_grip):
    tolerance = ARRIVAL_TOLERANCE.copy()
    if tight_grip:
        tolerance[5] = TIGHT_GRIP_TOLERANCE_TICKS
    return tolerance


def motion_rates(stage, multiplier, indices, smooth=False, direct=False, fast_cycle=False, sprint=False):
    if sprint:
        limit = {
            "grasp": (1100, 34), "tighten_grip": (250, 18), "release": (1950, 40),
            "at_pickup": (550, 22), "setup_open_claw": (1100, 27),
            "setup_return_to_start": (650, 22),
        }.get(stage)
        if stage in TRAVEL_PHASES:
            limit = (2050, 36) if any(i in (1, 2) for i in indices) else (3000, 42)
        if limit is not None:
            speed, acceleration = limit
            return min(speed, round(300 * multiplier)), min(acceleration, round(10 + 5 * (multiplier - 1)))
    if fast_cycle:
        limit = {
            "grasp": (510, 24), "tighten_grip": (220, 16), "release": (950, 28),
            "at_pickup": (330, 15), "setup_open_claw": (425, 20),
        }.get(stage)
        if stage in TRAVEL_PHASES:
            limit = (850, 22) if any(i in (1, 2) for i in indices) else (1800, 34)
        if limit is not None:
            speed, acceleration = limit
            return min(speed, round(180 * multiplier)), min(acceleration, round(10 + 5 * (multiplier - 1)))
    if direct and stage in ("grasp", "tighten_grip", "release", "setup_open_claw"):
        speed_cap, acceleration_cap = {
            "grasp": (255, 20),
            "tighten_grip": (170, 14),
            "release": (510, 25),
            "setup_open_claw": (340, 20),
        }[stage]
        return min(speed_cap, round(85 * multiplier)), min(acceleration_cap, round(10 + 5 * (multiplier - 1)))
    if stage in ("release", "setup_open_claw"):
        return min(340, round(85 * multiplier)), min(20, round(10 + 5 * (multiplier - 1)))
    if stage == "at_pickup" and smooth:
        return min(190, round(85 * multiplier)), min(12, round(10 + 2 * (multiplier - 1)))
    if stage not in TRAVEL_PHASES:
        return 85, 10
    gravity_loaded = any(index in (1, 2) for index in indices)
    if smooth:
        speed_cap, acceleration_cap = (510, 18) if gravity_loaded else (950, 28)
    else:
        speed_cap, acceleration_cap = (170, 12) if gravity_loaded else (340, 20)
    requested_speed = 85 + (95 if smooth else 85) * (multiplier - 1)
    return min(speed_cap, round(requested_speed)), min(acceleration_cap, round(10 + 5 * (multiplier - 1)))


def smooth_runs(steps, enabled):
    runs = []
    for step in steps:
        phase, _, indices, _ = step
        if enabled and is_streamed(phase, indices) and runs:
            prior_phase, marked, prior_indices, _ = runs[-1][-1]
            if prior_phase == phase and not marked and is_streamed(prior_phase, prior_indices):
                runs[-1].append(step)
                continue
        runs.append([step])
    return runs


def is_streamed(phase, indices):
    return phase in SMOOTH_PHASES and 5 not in indices


def stream_points(start, run, speed, acceleration_limit):
    points = np.array([start, *(step[3] for step in run)], dtype=float)
    distance = np.abs(np.diff(points, axis=0))
    durations = np.maximum.reduce((
        np.full(len(distance), 0.16),
        np.max(1.7 * distance / speed, axis=1),
        np.max(np.sqrt(12 * distance / acceleration_limit), axis=1),
    ))
    slopes = np.diff(points, axis=0) / durations[:, None]
    tangents = np.zeros_like(points)
    tangents[1:-1] = np.where(
        slopes[:-1] * slopes[1:] > 0,
        np.sign(slopes[1:]) * np.minimum(np.abs(slopes[:-1]), np.abs(slopes[1:])),
        0,
    )
    for i, duration in enumerate(durations):
        count = int(np.ceil(duration / 0.07))
        for k in range(1, count + 1):
            t = k / count
            point = ((2*t**3 - 3*t**2 + 1) * points[i]
                     + (t**3 - 2*t**2 + t) * duration * tangents[i]
                     + (-2*t**3 + 3*t**2) * points[i+1]
                     + (t**3 - t**2) * duration * tangents[i+1])
            yield duration / count, np.rint(point).astype(int), k == count


def send_step(bus, indices, goal, observed, speed, acceleration, speed_limits=None):
    if len(indices) > 1:
        bus.paired_target(indices, goal, observed, speed=speed, acceleration=acceleration,
                          speed_limits=speed_limits)
    else:
        index = indices[0]
        bus.target(index + 1, goal[index], speed=speed, acceleration=acceleration)


def stream_rates(phase, multiplier):
    speed, acceleration = zip(
        *(motion_rates(phase, multiplier, [i], smooth=True) for i in range(len(JOINTS))),
        strict=True,
    )
    acceleration_limit = np.array([
        min(1000, 110 * multiplier) if i in (1, 2) else min(2000, 240 * multiplier)
        for i in range(len(JOINTS))
    ]) if phase in TRAVEL_PHASES else np.full(len(JOINTS), 300)
    return np.array(speed), np.array(acceleration), acceleration_limit


def stream_travel(bus, observed, run, tolerance, multiplier):
    indices = sorted(set().union(*(step[2] for step in run)))
    points = np.vstack([observed, *(step[3] for step in run)])
    low = points.min(axis=0) - TRACKING_TICKS
    high = points.max(axis=0) + TRACKING_TICKS
    last = observed.copy()
    sent = set()
    nominal_voltage = min(bus.byte(2, 62), bus.byte(3, 62))
    low_voltage_samples = 0
    next_voltage_check = monotonic()
    speed, acceleration, acceleration_limit = stream_rates(run[-1][0], multiplier)
    began = monotonic()
    tracking_wait = 0.0
    planned_seconds = 0.0
    bus.prepare_stream(indices, speed, acceleration)
    for interval, target, waypoint_end in stream_points(observed, run, speed, acceleration_limit):
        planned_seconds += interval
        cycle_start = monotonic()
        minimum_change = 1 if waypoint_end else 3
        changed = [index for index in indices if abs(int(target[index] - last[index])) >= minimum_change]
        if not changed:
            sleep(interval)
            continue
        deadline = monotonic() + 1.2
        while True:
            actual = read_positions(bus)
            now = monotonic()
            if now >= next_voltage_check:
                voltage = min(bus.byte(2, 62), bus.byte(3, 62))
                low_voltage_samples = low_voltage_samples + 1 if voltage <= nominal_voltage - 8 else 0
                next_voltage_check = now + 0.2
                if low_voltage_samples >= 2:
                    raise RuntimeError(f"Servo supply fell from {nominal_voltage / 10:.1f} to {voltage / 10:.1f} V.")
            if np.any(actual < low) or np.any(actual > high):
                raise RuntimeError(f"Smooth travel left the taught joint corridor: {actual.tolist()}.")
            if np.all(np.abs(actual[indices] - last[indices]) <= tolerance[indices]):
                break
            if monotonic() >= deadline:
                raise RuntimeError(f"A joint could not keep up with smooth travel: {actual.tolist()}.")
            waiting = monotonic()
            sleep(0.04)
            tracking_wait += monotonic() - waiting
        bus.stream_goal(changed, target)
        sent.update(changed)
        last[changed] = target[changed]
        # Account for time already spent reading and writing COM4. If a joint
        # fell behind, never jump ahead to make up for the delay.
        remaining = cycle_start + interval - monotonic()
        if remaining > 0:
            sleep(remaining)
    for index in sent:
        if bus.word(index + 1, 42) != run[-1][3][index]:
            raise RuntimeError(f"ID {index + 1} did not retain the streamed final target.")
    final = wait_for_step(bus, observed, run[-1][3], indices, tolerance, run[-1][0])
    print(f"{run[-1][0]} timing: planned={planned_seconds:.1f}s, "
          f"elapsed={monotonic() - began:.1f}s, tracking waits={tracking_wait:.1f}s.", flush=True)
    return final


def handoff_axes(previous, step, following, allow_phase_change=False):
    phase, _, indices, target = step
    next_phase, _, next_indices, next_target = following
    same_travel_phase = phase == next_phase and phase in TRAVEL_PHASES
    if not same_travel_phase and not (allow_phase_change and (phase, next_phase) in TRAVEL_PHASE_HANDOFFS):
        return None
    continuing = {
        i for i in set(indices) & set(next_indices)
        if (int(target[i]) - int(previous[i])) * (int(next_target[i]) - int(target[i])) > 0
    }
    if not continuing:
        return None
    return tuple(i for i in indices if i not in continuing)


def replay(bus, initial, steps, check_grip, speed_multiplier=1.0, smooth=False, direct=False,
           fast_cycle=False, sprint=False, extra_grip=False, early_handoff=False):
    active = []
    stage = "start"
    began = monotonic()
    route_started = None
    try:
        actual = stable_positions(bus)
        if np.max(np.abs(actual - initial)) > 4:
            raise RuntimeError("The arm moved after preview. Start again from its new pose.")
        for joint, tick in enumerate(actual, 1):
            active.append(joint)
            bus.target(joint, tick)
            if not bus.byte(joint, 40):
                bus.torque(joint, 1)

        deadline = monotonic() + (0.24 if sprint else 1.0)
        while monotonic() < deadline:
            if np.max(np.abs(read_positions(bus) - actual)) > HOLD_DRIFT_TICKS:
                raise RuntimeError("The arm could not hold the starting pose.")
            sleep(0.05)

        previous = read_positions(bus)
        previous_at = monotonic()
        sprint_voltage = min(bus.byte(2, 62), bus.byte(3, 62)) if sprint else None
        tight_grip = False
        route_step = 0
        runs = smooth_runs(steps, smooth)
        planned_previous = initial
        for run_index, run in enumerate(runs):
            stage, marked, indices, goal = run[-1]
            counted_step = not stage.startswith("setup_")
            if counted_step:
                if route_started is None:
                    route_started = monotonic()
                    print(f"Setup elapsed: {route_started - began:.2f}s.", flush=True)
                route_step += len(run)
            if stage == "grasp" and extra_grip:
                tight_grip = True
            elif stage == "release":
                tight_grip = False
            tolerance = step_tolerance(tight_grip)
            quick_handoff = ((sprint or (fast_cycle and stage in TRAVEL_PHASES))
                             and monotonic() - previous_at <= 0.08)
            observed = previous.copy() if quick_handoff else read_positions(bus)
            drift = observed - previous
            if np.max(np.abs(drift)) > HOLD_DRIFT_TICKS:
                index = int(np.argmax(np.abs(drift)))
                raise RuntimeError(f"{JOINTS[index]} drifted {drift[index]:+d} ticks before the next segment.")
            moving = sorted(set().union(*(step[2] for step in run)))
            speed, acceleration = motion_rates(stage, speed_multiplier, moving, smooth=smooth or direct,
                                               direct=direct, fast_cycle=fast_cycle, sprint=sprint)
            print(f"{stage}: " + ", ".join(f"{JOINTS[i]}={goal[i]}" for i in moving), flush=True)
            step_started = monotonic()
            command_started = step_started
            direct_pickup = smooth and stage == "at_pickup" and len(run) == 1 and is_streamed(stage, indices)
            if direct_pickup:
                print("Single synchronized descent to pickup.", flush=True)
            if smooth and is_streamed(stage, indices) and not direct_pickup:
                previous = stream_travel(bus, observed, run, tolerance, speed_multiplier)
            else:
                nominal_voltage = None
                if direct and (is_streamed(stage, indices) or stage == "setup_return_to_start"):
                    nominal_voltage = sprint_voltage
                    if nominal_voltage is None:
                        nominal_voltage = min(bus.byte(2, 62), bus.byte(3, 62))
                speed_limits = None
                if sprint and stage in TRAVEL_PHASES:
                    speed_limits = {
                        index: motion_rates(stage, speed_multiplier, [index], True, True, True, True)[0]
                        for index in indices
                    }
                command_started = monotonic()
                send_step(bus, indices, goal, observed, speed, acceleration, speed_limits)
                settle_seconds = (
                    (0.0 if sprint else 0.025 if fast_cycle else 0.05)
                    if direct and stage in TRAVEL_PHASES else SETTLE_SECONDS
                )
                settle_axes = None
                handoff_direction = None
                next_phase_handoff = None
                if sprint and run_index + 1 < len(runs):
                    following = runs[run_index + 1][0]
                    settle_axes = handoff_axes(planned_previous, run[-1], following)
                    if early_handoff:
                        blend_axes = settle_axes if not marked else None
                        if following[0] != stage and not (stage == "lift_clear" and check_grip):
                            blend_axes = handoff_axes(planned_previous, run[-1], following, allow_phase_change=True)
                            if blend_axes is not None:
                                next_phase_handoff = following[0]
                        if blend_axes is not None:
                            handoff_direction = np.zeros(len(JOINTS), dtype=int)
                            for index in set(indices) - set(blend_axes):
                                handoff_direction[index] = np.sign(following[3][index] - goal[index])
                    if direct and stage == "park" and not marked and following[0] == "park":
                        settle_axes = ()
                        tolerance = np.minimum(tolerance, (20, 32, 28, 20, 20, 30))
                if sprint and stage == "at_pickup":
                    settle_seconds = 0.0
                elif sprint and stage in ("grasp", "release"):
                    settle_axes = ()
                previous = wait_for_step(
                    bus, observed, goal, indices, tolerance, stage, nominal_voltage, settle_seconds,
                    settle_axes, handoff_direction=handoff_direction, next_phase=next_phase_handoff,
                )
            planned_previous = goal
            accepted_at = monotonic()
            if direct and counted_step:
                label = str(route_step) if len(run) == 1 else f"{route_step-len(run)+1}–{route_step}"
                print(f"Step {label} ({stage}): {accepted_at - step_started:.2f}s, "
                      f"handoff={command_started - previous_at:.2f}s, "
                      f"command and feedback={accepted_at - command_started:.2f}s.", flush=True)
            previous_at = accepted_at
            if stage == "lift_clear" and marked and check_grip:
                previous = confirm_transfer(bus, goal, tolerance)
                previous_at = monotonic()
                check_grip = False
        print("Route complete. Joint feedback reached the taught waypoints.")
    except (RuntimeError, OSError) as error:
        raise RuntimeError(f"At {stage}: {error}") from error
    finally:
        shutdown_started = monotonic()
        release_order = active[::-1]
        group_sent = False
        if sprint and len(release_order) > 1:
            try:
                group_sent = bus.release_group(release_order)
            except (RuntimeError, OSError):
                pass
        for joint in release_order:
            try:
                released = False
                if group_sent:
                    try:
                        released = bus.byte(joint, 40) == 0
                    except (RuntimeError, OSError):
                        pass
                if not released:
                    bus.torque(joint, 0)
                    if bus.byte(joint, 40) != 0:
                        raise RuntimeError("torque still enabled")
                print(f"ID {joint}: torque off confirmed.")
            except (RuntimeError, OSError) as error:
                print(f"ID {joint}: could not confirm torque off ({error}). Use the servo power switch.")
        finished = monotonic()
        print(f"Torque shutdown elapsed: {finished - shutdown_started:.2f}s.")
        print(f"Replay elapsed: {finished - began:.2f} seconds (including setup, handoffs, any grip confirmation, and torque shutdown).")


def route_file(name):
    if name is None:
        return ROUTE
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", name):
        raise ValueError("Route names use up to 32 lowercase letters, digits, hyphens, or underscores.")
    return ROUTE.with_name(f"mango_pickup_route_{name}.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--teach", "--restart-teach", action="store_true", help="Clear prior pickup captures and teach a new route.")
    modes.add_argument("--preview", action="store_true")
    modes.add_argument("--run", action="store_true")
    parser.add_argument("--confirm-grip", action="store_true", help="Pause after lift for a visual grip check.")
    parser.add_argument("--grip-extra", type=int,
                        help=f"Override the route's extra grip, in ticks (0 to {MAX_GRIP_EXTRA_TICKS}).")
    parser.add_argument("--speed", type=float, default=1.0, help="Travel speed multiplier from 1 to 10.")
    movement = parser.add_mutually_exclusive_group()
    movement.add_argument("--smooth", action="store_true", help="Stream acceleration-limited travel through compatible waypoints.")
    movement.add_argument("--direct", action="store_true", help="Send one synchronized target per taught pose, without interpolation.")
    parser.add_argument("--fast-cycle", action="store_true", help="Increase direct-replay rates and shorten travel handoffs.")
    parser.add_argument("--sprint", action="store_true", help="Use higher direct replay rates with the same tracking checks.")
    parser.add_argument("--early-handoff", action="store_true",
                        help="In sprint mode, give joints continuing in the same direction a small lead at intermediate waypoints.")
    parser.add_argument("--route", help="Save or run a separate named route.")
    args = parser.parse_args()
    route_path = route_file(args.route)
    if args.grip_extra is None:
        args.grip_extra = DEFAULT_ROUTE_GRIP.get(args.route, 0)
    if args.sprint and not args.direct:
        parser.error("--sprint requires --direct.")
    if args.early_handoff and not args.sprint:
        parser.error("--early-handoff requires --sprint.")
    if args.sprint:
        args.fast_cycle = True
    if args.fast_cycle and not args.direct:
        parser.error("--fast-cycle requires --direct.")
    if not 1 <= args.speed <= 10:
        parser.error("--speed must be between 1 and 10.")
    if not 0 <= args.grip_extra <= MAX_GRIP_EXTRA_TICKS:
        parser.error(f"--grip-extra must be between 0 and {MAX_GRIP_EXTRA_TICKS} ticks.")
    calibration = json.loads(CALIBRATION.read_text(encoding="utf-8"))
    teaching = args.teach
    if not teaching:
        if not route_path.is_file():
            raise RuntimeError("No taught route saved. Run --teach first.")
        saved = json.loads(route_path.read_text(encoding="utf-8"))
        if saved["calibration"] != calibration:
            raise RuntimeError("Calibration changed since this route was taught. Teach it again.")
        start, taught_steps = build_route(saved["poses"], calibration, coordinated=args.smooth or args.direct)
        steps = tighten_grip(start, taught_steps, calibration, args.grip_extra)
        phase, marked, indices, goal = steps[-1]
        if phase == "park":
            grasp_index = next(i for i, step in enumerate(taught_steps) if step[0] == "grasp")
            open_pose = taught_steps[grasp_index - 1][3] if grasp_index else start
            close_tick = taught_steps[grasp_index][3][5]
            open_tick = open_pose[5]
            if close_tick == open_tick:
                raise RuntimeError("The taught grasp does not establish a closing direction.")
            close_limit = "range_min" if close_tick < open_tick else "range_max"
            goal = goal.copy()
            goal[5] = calibration["gripper"][close_limit]
            indices = sorted(set(indices) | {5})
            steps = [*steps[:-1], (phase, marked, indices, goal)]
        print("Start ticks:", start.tolist())
        print(f"Extra grip: {args.grip_extra} ticks.")
        caps = "510 ticks/s for shoulder/elbow and 950 ticks/s for other travel joints" if args.smooth or args.direct else "2x for shoulder/elbow and 4x otherwise"
        if args.fast_cycle:
            caps = "850 ticks/s for shoulder/elbow and 1800 ticks/s for other travel joints"
        if args.sprint:
            caps = "2050 ticks/s for shoulder/elbow and 3000 ticks/s for other travel joints"
        print(f"Requested travel speed: {args.speed:g}x, capped at {caps}.")
        print("The pickup approach and gripper use separate speed limits.")
        if args.smooth:
            print(f"Smooth travel: {len(smooth_runs(steps, True))} motion phases from {len(steps)} taught steps.")
        if args.direct:
            print(f"Direct replay: {len(taught_steps)} taught steps. No interpolated path targets.")
        for number, (phase, _, indices, goal) in enumerate(steps, 1):
            print(f"{number}. {phase}: " + ", ".join(f"{JOINTS[i]}={goal[i]}" for i in indices))
        if args.preview:
            print("Preview only. COM4 was not opened.")
            return
    bus = PickupBus()
    try:
        verify_bus(bus, calibration)
        if teaching:
            if args.route is None:
                DRAFT.unlink(missing_ok=True)
            route_path.unlink(missing_ok=True)
            teach(bus, calibration, route_path)
        else:
            if args.sprint:
                bus.try_fast_feedback()
            initial = stable_positions(bus)
            setup = approach_start(initial, start, calibration, coordinated=args.direct)
            print("Current ticks:", initial.tolist())
            for phase, _, indices, goal in setup:
                print(phase + ": " + ", ".join(f"{JOINTS[i]}={goal[i]}" for i in indices))
            print("Start with the claw empty. The arm goes straight to the taught start without cycling the claw.")
            print("Check the return-to-start path and the taught sweep.")
            print("Keep the drive disabled and hands clear. Have a support ready if torque releases.")
            if input("Type PICK DEMO to execute once: ") == "PICK DEMO":
                replay(bus, initial, setup + steps, args.confirm_grip, speed_multiplier=args.speed,
                       smooth=args.smooth, direct=args.direct, fast_cycle=args.fast_cycle, sprint=args.sprint,
                       extra_grip=bool(args.grip_extra), early_handoff=args.early_handoff)
    finally:
        bus.port.closePort()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        raise SystemExit(f"Stopped: {error}") from None

