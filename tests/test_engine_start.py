import csv
import importlib.util
import tempfile
import unittest
from pathlib import Path


SPEC = importlib.util.spec_from_file_location(
    "analyze_engine_start", Path(__file__).resolve().parents[1] / "scripts/analyze_engine_start.py")
analysis = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(analysis)


def recording(release=3.0, end=6.0):
    rows = []
    for frame in range(-1, round(end / 0.02) + 1):
        time = round(frame * 0.02, 6)
        for uid, ramp, nominal in [("101", 1.0, 1000), ("102", 2.0, 2000)]:
            isp = 250 + max(0, time - release) * 10
            fraction = min(1, max(0, time / ramp))
            rows.append({
                "frame_id": frame + 1, "frame_ut_s": 1000 + time,
                "frame_end_ut_s": 1000 + time, "ut_s": 1000 + time,
                "stage_number": 5, "clamps_attached": 2 if time < release else 0,
                "pilot_throttle": 0, "engine_uid": uid,
                "engine_name": "Test engine", "engine_tag": "launch",
                "engine_stage": 5, "selected_by_tag": False,
                "ignited": time >= 0, "flameout": False,
                "thrust_kn": nominal * fraction * isp / 250,
                # Simulate a mod that reports changing availability during startup.
                "available_thrust_kn": nominal * max(fraction, 0.001) * isp / 250,
                "max_thrust_kn": nominal * isp / 250, "isp_s": isp,
                "mass_flow_mg_s": nominal * fraction / 250 / 9.80665,
                "thrust_limit_pct": 100,
            })
    return rows


class EngineStartTests(unittest.TestCase):
    def test_two_engines_pressure_correction_and_mechjeb_timing(self):
        report, curves = analysis.analyze(recording())
        self.assertAlmostEqual(report["all_clamps_departed_dt_s"], 3)
        first, second = report["engines"]
        self.assertAlmostEqual(first["first_99_dt_s"], 1, places=5)
        self.assertAlmostEqual(second["first_99_dt_s"], 1.98, places=5)
        self.assertAlmostEqual(report["recommended_hold_down_s"], 2.44, places=5)
        self.assertAlmostEqual(second["fraction_at_clamp_departure"], 1)
        self.assertAlmostEqual(curves["aggregate"][-1][1], 1)
        # A zero pilot input must not invalidate MechJeb's full-throttle launch.
        self.assertTrue(all(e["valid_reference"] for e in report["engines"]))

    def test_failed_engine_blocks_aggregate_and_recommendation(self):
        rows = recording()
        for row in rows:
            if row["engine_uid"] == "102" and row["ignited"]:
                row["thrust_kn"] = 0
                row["flameout"] = True
        report, curves = analysis.analyze(rows)
        self.assertIsNone(report["recommended_hold_down_s"])
        self.assertNotIn("aggregate", curves)

    def test_partial_throttle_is_not_a_full_power_reference(self):
        rows = recording()
        for row in rows:
            row["thrust_kn"] *= 0.5
        report, curves = analysis.analyze(rows)
        self.assertFalse(any(e["valid_reference"] for e in report["engines"]))
        self.assertFalse(curves)

    def test_engine_that_never_ignites_is_kept_in_launch_group(self):
        rows = recording()
        for row in rows:
            if row["engine_uid"] == "102":
                row["ignited"] = False
                row["thrust_kn"] = 0
        report, curves = analysis.analyze(rows)
        self.assertEqual(len(report["engines"]), 2)
        self.assertEqual(report["engines"][1]["error"], "Engine in launch group never ignited")
        self.assertIsNone(report["recommended_hold_down_s"])
        self.assertNotIn("aggregate", curves)

    def test_no_preignition_baseline_is_rejected(self):
        report, curves = analysis.analyze([row for row in recording() if row["ignited"]])
        self.assertFalse(curves)
        self.assertTrue(all(e["error"] == "Missing pre-ignition baseline" for e in report["engines"]))

    def test_unstable_reference_is_rejected(self):
        rows = recording()
        for row in rows:
            if row["ut_s"] >= 1005:
                row["thrust_kn"] *= 1.1 if row["frame_id"] % 2 else 0.9
        report, curves = analysis.analyze(rows)
        self.assertIsNone(report["recommended_hold_down_s"])
        self.assertFalse(curves)

    def test_sampling_gap_invalidates_timing(self):
        rows = [r for r in recording() if not 1000.5 < r["ut_s"] < 1000.9]
        report, _ = analysis.analyze(rows)
        self.assertTrue(all("Sampling gaps" in e["error"] for e in report["engines"]))

    def test_slow_frame_disables_recommendation(self):
        rows = recording()
        rows[0]["frame_end_ut_s"] += 0.3
        report, _ = analysis.analyze(rows)
        self.assertIsNone(report["recommended_hold_down_s"])
        self.assertTrue(any("multiple ticks" in message for message in report["warnings"]))

    def test_partial_and_complete_clamp_departure(self):
        rows = recording()
        for row in rows:
            if 1002.5 <= row["frame_ut_s"] < 1003:
                row["clamps_attached"] = 1
        report, _ = analysis.analyze(rows)
        self.assertAlmostEqual(report["first_clamp_departure_dt_s"], 2.5)
        self.assertAlmostEqual(report["all_clamps_departed_dt_s"], 3)

    def test_missing_release_is_explicit(self):
        rows = recording()
        for row in rows:
            row["clamps_attached"] = 2
        report, _ = analysis.analyze(rows)
        self.assertIsNone(report["all_clamps_departed_dt_s"])
        self.assertIn("Complete clamp departure was not observed", report["warnings"])

    def test_late_upper_stage_is_excluded(self):
        rows = recording()
        for row in list(rows):
            if row["engine_uid"] == "101":
                upper = dict(row, engine_uid="103", engine_stage=2, ignited=row["ut_s"] >= 1004,
                             thrust_kn=0 if row["ut_s"] < 1004 else row["thrust_kn"])
                rows.append(upper)
        report, _ = analysis.analyze(rows)
        self.assertEqual(len(report["engines"]), 2)

    def test_dip_restarts_confirmation_window(self):
        points = [(0, 0), (0.1, 1), (0.2, 0.98), (0.3, 1), (0.4, 1), (0.5, 1), (0.6, 1)]
        start, confirmed = analysis.sustained_time(points, 0.99, 0.25, 0.2)
        self.assertEqual((start, confirmed), (0.3, 0.6))

    def test_aggregate_aligns_engine_reads_to_common_time(self):
        rows = recording()
        for row in rows:
            if row["engine_uid"] == "102":
                row["ut_s"] += 0.02
                time = row["ut_s"] - 1000
                row["thrust_kn"] = 2000 * min(1, max(0, time / 2)) * row["isp_s"] / 250
        _, curves = analysis.analyze(rows)
        at_one_second = next(f for t, f in curves["aggregate"] if abs(t - 1) < 1e-6)
        self.assertAlmostEqual(at_one_second, 2 / 3, places=5)

    def test_csv_roundtrip_and_lvd_segment_durations(self):
        rows = recording()
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "input.csv"
            with path.open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
            loaded = analysis.load_rows(path)
            report, curves = analysis.analyze(loaded)
            output = Path(temporary) / "analysis"
            analysis.write_outputs(output, report, curves, 0.1)
            with (output / "lvd_segments_aggregate.csv").open() as stream:
                segments = list(csv.DictReader(stream))
            self.assertAlmostEqual(sum(float(s["duration_s"]) for s in segments), 6, places=5)
            self.assertTrue(all(float(s["duration_s"]) > 0 for s in segments))
            self.assertTrue(all(0 <= float(s["throttle_pct"]) <= 100 for s in segments))


if __name__ == "__main__":
    unittest.main()
