#!/usr/bin/env python3
"""Analyze passive kOS startup recordings and export effective LVD throttle curves."""

import argparse
import bisect
import csv
import json
import math
from collections import defaultdict
from pathlib import Path
from statistics import median


def active(row):
    return row["ignited"] or row["thrust_kn"] > 0.01


def load_rows(path):
    rows = []
    text_fields = {"engine_uid", "engine_name", "engine_tag"}
    bool_fields = {"ignited", "flameout", "selected_by_tag"}
    with Path(path).open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        required = {"frame_id", "frame_ut_s", "frame_end_ut_s", "ut_s",
                    "clamps_attached", "pilot_throttle", "engine_uid", "engine_name",
                    "engine_tag", "ignited", "flameout", "thrust_kn", "isp_s",
                    "available_thrust_kn", "thrust_limit_pct", "engine_stage", "selected_by_tag"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError("Not an engine startup recording: required columns are missing")
        for line, source in enumerate(reader, 2):
            row = {}
            for key, value in source.items():
                if key is None or value is None:
                    raise ValueError(f"Incomplete CSV row at line {line}")
                if key in text_fields:
                    row[key] = value
                elif key in bool_fields:
                    if value.lower() not in {"true", "false"}:
                        raise ValueError(f"Invalid Boolean at line {line}: {key}")
                    row[key] = value.lower() == "true"
                else:
                    row[key] = float(value)
                    if not math.isfinite(row[key]):
                        raise ValueError(f"Non-finite measurement at line {line}: {key}")
            rows.append(row)
    if not rows:
        raise ValueError("Recording is empty")
    return sorted(rows, key=lambda row: (row["frame_id"], row["ut_s"]))


def sustained_time(points, threshold, hold, max_gap):
    start = previous = None
    for time, value in points:
        if value < threshold:
            start = previous = None
            continue
        if start is None or time - previous > max_gap:
            start = time
        previous = time
        if time - start >= hold - 1e-6:
            return start, time
    return None, None


def interpolate(points, time):
    times = [point[0] for point in points]
    index = bisect.bisect_right(times, time)
    if index == 0:
        return points[0][1]
    if index >= len(points):
        return points[-1][1]
    left, right = points[index - 1], points[index]
    if right[0] == left[0]:
        return right[1]
    return left[1] + (right[1] - left[1]) * (time - left[0]) / (right[0] - left[0])


def analyze(rows, window=1.0, hold=0.25, margin=0.2, max_gap=0.2):
    frames = {}
    frame_rows = defaultdict(dict)
    engines = defaultdict(list)
    for row in rows:
        frames.setdefault(row["frame_id"], row)
        if row["engine_uid"] in frame_rows[row["frame_id"]]:
            raise ValueError("Duplicate engine sample in a frame")
        frame_rows[row["frame_id"]][row["engine_uid"]] = row
        engines[row["engine_uid"]].append(row)
    ordered_frames = sorted(frames.values(), key=lambda row: row["frame_ut_s"])
    initial_clamps = ordered_frames[0]["clamps_attached"]
    if initial_clamps < 1:
        raise ValueError("Recording must begin with attached clamps")
    ignition_rows = [row for row in rows if active(row)]
    if not ignition_rows:
        raise ValueError("No engine ignition was observed")
    ignition_ut = min(row["ut_s"] for row in ignition_rows)
    first_departure = next((r["frame_ut_s"] for r in ordered_frames
                            if r["clamps_attached"] < initial_clamps), None)
    release_ut = next((r["frame_ut_s"] for r in ordered_frames
                       if r["clamps_attached"] == 0), None)
    release_interval = None
    if release_ut is not None:
        index = next(i for i, row in enumerate(ordered_frames) if row["clamps_attached"] == 0)
        release_interval = (ordered_frames[index]["frame_end_ut_s"] -
                            ordered_frames[max(0, index - 1)]["frame_ut_s"])
    report = {
        "observed_ignition_ut_s": ignition_ut,
        "first_clamp_departure_dt_s": None if first_departure is None else first_departure - ignition_ut,
        "all_clamps_departed_dt_s": None if release_ut is None else release_ut - ignition_ut,
        "clamp_departure_observation_interval_s": release_interval,
        "steady_window_s": window, "confirmation_hold_s": hold, "margin_s": margin,
        "max_frame_span_s": max(r["frame_end_ut_s"] - r["frame_ut_s"] for r in ordered_frames),
        "recommended_hold_down_s": None, "engines": [], "warnings": [],
        "reference_method": "Measured steady thrust divided by Isp; 99% of this reference, not independent engine certification",
    }
    curves = {}
    reference_weights = {}
    launch_stages = {r["engine_stage"] for r in ignition_rows
                     if release_ut is None or r["ut_s"] <= release_ut}
    report["cohort_method"] = "Explicit engine tag, or engines sharing staging indices with pre-release activations"
    for uid, samples in engines.items():
        samples.sort(key=lambda row: row["ut_s"])
        first = next((row for row in samples if active(row)), None)
        expected = samples[0]["selected_by_tag"] or samples[0]["engine_stage"] in launch_stages
        # Keep failed engines in the inferred launch stage, even without ignition.
        if not expected:
            continue
        identity = samples[0]
        zero_samples = [] if first is None else [r for r in samples if r["ut_s"] < first["ut_s"] and not active(r)]
        gap = max((b["ut_s"] - a["ut_s"] for a, b in zip(samples, samples[1:])), default=0)
        entry = {
            "uid": uid, "name": identity["engine_name"], "tag": identity["engine_tag"],
            "engine_stage": identity["engine_stage"],
            "ignition_dt_s": None if first is None else first["ut_s"] - ignition_ut,
            "ignition_observation_interval_s": None if not zero_samples else first["ut_s"] - zero_samples[-1]["ut_s"],
            "max_sample_gap_s": gap, "valid_reference": False,
            "first_99_dt_s": None, "first_99_since_engine_ignition_s": None,
            "confirmed_99_dt_s": None, "fraction_at_clamp_departure": None,
            "last_sample_before_observed_departure_dt_s": None,
            "first_99_observation_interval_s": None,
        }
        report["engines"].append(entry)
        if first is None:
            entry["error"] = "Engine in launch group never ignited"
            continue
        if not zero_samples:
            entry["error"] = "Missing pre-ignition baseline"
            continue
        # F / Isp is proportional to mass flow. This removes the pressure-dependent
        # Isp change after lift-off without trusting mod-dependent AVAILABLETHRUST.
        eligible = [r for r in samples if r["ut_s"] >= first["ut_s"] and
                    r["ignited"] and not r["flameout"] and r["isp_s"] > 0]
        if not eligible:
            entry["error"] = "No healthy thrust samples"
            continue
        tail_end = samples[-1]["ut_s"]
        tail = [r for r in eligible if r["ut_s"] >= tail_end - window - 1e-6]
        if len(tail) < 3 or tail[-1]["ut_s"] - tail[0]["ut_s"] < window * 0.9:
            entry["error"] = "Not enough healthy data in the final steady window"
            continue
        reference = median(r["thrust_kn"] / r["isp_s"] for r in tail)
        spread = ((max(r["thrust_kn"] / r["isp_s"] for r in tail) -
                   min(r["thrust_kn"] / r["isp_s"] for r in tail)) / reference) if reference > 0 else math.inf
        entry["reference_spread_fraction"] = spread if math.isfinite(spread) else None
        if reference <= 0 or spread > 0.03:
            entry["error"] = "Final reference is zero or varies by more than 3%"
            continue
        # MAINTHROTTLE is the kOS override, and PILOTMAINTHROTTLE is pilot input.
        # Neither is a measurement of another autopilot's actual throttle command.
        # Check steady output against available thrust only after spool-up is over.
        nominal_fractions = [r["thrust_kn"] / r["available_thrust_kn"]
                             for r in tail if r["available_thrust_kn"] > 0]
        if len(nominal_fractions) != len(tail) or median(nominal_fractions) < 0.98:
            entry["error"] = "Steady output is below 98% of reported available thrust"
            continue
        if gap > max_gap:
            entry["error"] = "Sampling gaps exceed the permitted timing uncertainty"
            continue
        # A changed thrust limiter or engine failure invalidates the startup run.
        startup = [r for r in samples if r["ut_s"] >= first["ut_s"]]
        if any(abs(r["thrust_limit_pct"] - first["thrust_limit_pct"]) > 1e-6 or
               r["flameout"] or not r["ignited"] for r in startup):
            entry["error"] = "Thrust limiter changed or engine lost ignition during the measurement"
            continue
        launch_isp = next(r["isp_s"] for r in eligible)
        entry["valid_reference"] = True
        entry["reference_launch_thrust_kn"] = reference * launch_isp
        entry["thrust_limit_pct"] = first["thrust_limit_pct"]
        points = [(r["ut_s"] - ignition_ut, r["thrust_kn"] / r["isp_s"] / reference if r["isp_s"] > 0 else 0)
                  for r in samples]
        curves[uid] = points
        reference_weights[uid] = reference * launch_isp
        crossing = next((time for time, value in points if value >= 0.99), None)
        entry["first_99_dt_s"] = crossing
        if crossing is not None:
            entry["first_99_since_engine_ignition_s"] = crossing - entry["ignition_dt_s"]
            crossing_index = next(i for i, (t, _) in enumerate(points) if t == crossing)
            if crossing_index > 0:
                entry["first_99_observation_interval_s"] = crossing - points[crossing_index - 1][0]
        _, confirmed = sustained_time(points, 0.99, hold, max_gap)
        entry["confirmed_99_dt_s"] = confirmed
        if release_ut is not None:
            # Use an actually observed pre-release sample, without interpolation.
            before = [(t, f) for t, f in points if t <= release_ut - ignition_ut]
            if before:
                entry["fraction_at_clamp_departure"] = before[-1][1]
                entry["last_sample_before_observed_departure_dt_s"] = before[-1][0]
    all_valid = report["engines"] and all(e["valid_reference"] for e in report["engines"])
    if all_valid and all(e["confirmed_99_dt_s"] is not None for e in report["engines"]):
        report["recommended_hold_down_s"] = max(e["confirmed_99_dt_s"] for e in report["engines"]) + margin
    if release_ut is None:
        report["warnings"].append("Complete clamp departure was not observed")
    if report["max_frame_span_s"] > max_gap:
        report["warnings"].append("Engine reads span multiple ticks; increase kOS IPU or record fewer engines")
        report["recommended_hold_down_s"] = None
    if not all_valid:
        report["warnings"].append("Some launch engines have no valid reference; aggregate profile is omitted")
    if all_valid:
        total_weight = sum(reference_weights.values())
        aggregate = []
        for frame in ordered_frames:
            same_frame = frame_rows[frame["frame_id"]]
            if any(uid not in same_frame for uid in curves):
                continue
            # Compare engines at one common time; their reads can span several ticks.
            value = sum(interpolate(curves[uid], frame["frame_ut_s"] - ignition_ut) * weight
                        for uid, weight in reference_weights.items()) / total_weight
            aggregate.append((frame["frame_ut_s"] - ignition_ut, value))
        curves["aggregate"] = aggregate
    return report, curves


def write_outputs(directory, report, curves, step):
    directory.mkdir(parents=True, exist_ok=True)
    for uid, points in curves.items():
        safe_uid = "".join(c for c in uid if c.isalnum() or c in "-_")
        with (directory / f"profile_{safe_uid}.csv").open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["time_since_ignition_s", "measured_thrust_fraction", "effective_throttle_pct"])
            writer.writerows((f"{t:.6f}", f"{f:.8f}", f"{100 * min(1, max(0, f)):.6f}") for t, f in points)
        end = points[-1][0]
        times = {0.0, end}
        times.update(i * step for i in range(1, math.ceil(end / step)) if i * step < end)
        for event in (report["all_clamps_departed_dt_s"], report["recommended_hold_down_s"]):
            if event is not None and 0 < event < end:
                times.add(event)
        times = sorted({round(t, 6) for t in times})
        initial = min(1, max(0, interpolate(points, 0))) * 100
        with (directory / f"lvd_segments_{safe_uid}.csv").open("w", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["duration_s", "throttle_pct"])
            for left, right in zip(times, times[1:]):
                writer.writerow([f"{right - left:.6f}", f"{100 * min(1, max(0, interpolate(points, right))):.6f}"])
        report.setdefault("lvd_initial_throttle_pct", {})[uid] = initial
    (directory / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--steady-window", type=float, default=1.0)
    parser.add_argument("--hold", type=float, default=0.25)
    parser.add_argument("--margin", type=float, default=0.2)
    parser.add_argument("--profile-step", type=float, default=0.1)
    args = parser.parse_args()
    if not all(math.isfinite(value) for value in (args.steady_window, args.hold, args.profile_step, args.margin)) or \
            min(args.steady_window, args.hold, args.profile_step) <= 0 or args.margin < 0:
        parser.error("window, hold and profile step must be positive; margin must be non-negative")
    try:
        report, curves = analyze(load_rows(args.csv), args.steady_window, args.hold, args.margin)
        destination = args.output or args.csv.with_suffix("")
        write_outputs(destination, report, curves, args.profile_step)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"ERROR: {error}\n")
    print(f"Observed ignition UT: {report['observed_ignition_ut_s']:.6f}")
    release = report["all_clamps_departed_dt_s"]
    print("All clamps departed: " + ("not observed" if release is None else f"+{release:.3f} s"))
    if report["clamp_departure_observation_interval_s"] is not None:
        print(f"Clamp departure observation interval: {report['clamp_departure_observation_interval_s']:.3f} s")
    for engine in report["engines"]:
        crossing = engine["first_99_dt_s"]
        fraction = engine["fraction_at_clamp_departure"]
        print(f"{engine['name']} [{engine['uid']}]: 99% at " +
              ("unavailable" if crossing is None else f"+{crossing:.3f} s") +
              ("" if fraction is None else f"; last sample before observed release {100 * fraction:.2f}%") +
              (f"; {engine['error']}" if "error" in engine else ""))
    recommended = report["recommended_hold_down_s"]
    print("Suggested hold-down for this run: " +
          ("unavailable" if recommended is None else f"{recommended:.3f} s (includes confirmation and margin)"))
    for warning_message in report["warnings"]:
        print("WARNING: " + warning_message)
    print(f"Saved analysis and LVD tables: {destination}")


if __name__ == "__main__":
    main()
