import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from paste_catalog import PasteIdentityRequired, find_pastes, load_catalog, read_paste_csv, save_import
from rf100 import Oven, RF100Error
from thermal_model import estimate_joint, sample_curve, seconds_above


class CatalogTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name)
        self.database = self.directory / "profiles.sqlite3"

    def csv(self, content):
        path = self.directory / "profiles.csv"
        path.write_text(content, encoding="utf-8-sig")
        return path

    def test_round_trip_for_plain_curve(self):
        path = self.csv("elapsed_s,board_temperature_c\n0,25\n60,150\n")
        with self.assertRaises(PasteIdentityRequired):
            read_paste_csv(path)
        profiles = read_paste_csv(path, {"maker": "Bench sample", "part": "A-1"})
        save_import(profiles, self.database)
        matches = find_pastes(load_catalog(database=self.database), "a-1")
        self.assertEqual(matches[0]["curve"], [[0, 25], [60, 150]])
        save_import(profiles, self.database)
        self.assertEqual(len(find_pastes(load_catalog(database=self.database), "a-1")), 1)

    def test_bulk_csv_can_use_decimal_comma(self):
        path = self.csv(
            "maker;part;alloy;elapsed_s;temperature_c;threshold_c\n"
            "Bench;A-1;SAC305;60;150,5;217\nBench;A-1;;0;23,5;\n"
            "Bench;B-2;;0;23;\nBench;B-2;;60;150;\n"
        )
        first, second = read_paste_csv(path)
        self.assertEqual(first["curve"], [(0, 23.5), (60, 150.5)])
        self.assertEqual(first["threshold_c"], 217)
        self.assertEqual(second["part"], "B-2")

    def test_rejects_duplicate_times_and_nonfinite_temperatures(self):
        for rows in ("0,25\n0,150\n", "0,nan\n50,150\n"):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                read_paste_csv(self.csv("elapsed_s,temperature_c\n" + rows), {"maker": "Bench", "part": "A-1"})


class JointEstimateTests(unittest.TestCase):
    def test_constant_oven_matches_exponential(self):
        actual = estimate_joint([(0, 100), (20, 100)], lag_seconds=20, initial_c=20)
        self.assertAlmostEqual(actual[-1][1], 100 - 80 * math.exp(-1))

    def test_linear_ramp_produces_the_same_result_at_different_sampling_rates(self):
        coarse = estimate_joint([(0, 20), (100, 220)], 20)
        fine = estimate_joint([(t, 20 + 2 * t) for t in range(101)], 20)
        self.assertAlmostEqual(coarse[-1][1], fine[-1][1])
        self.assertLess(fine[-1][1], 220)

    def test_threshold_interpolates_crossings(self):
        self.assertEqual(seconds_above([(0, 200), (30, 230), (60, 200)], 217), 26)
        self.assertEqual(seconds_above([(0, 217), (30, 217)], 217), 0)
        with self.assertRaises(ValueError):
            estimate_joint([(0, 20)], 0)

    def test_preview_keeps_original_curve_breakpoints(self):
        points = [(0, 25), (2.5, 120), (5, 150)]
        result = sample_curve(points)
        self.assertIn((2.5, 120), result)
        self.assertEqual(result[-1], (5, 150))


class StopTests(unittest.TestCase):
    def test_failed_heater_ack_still_attempts_fan_and_run_disable(self):
        oven = Oven("test")
        oven._exchange = Mock(side_effect=(RF100Error("missing"), bytes.fromhex("a0 35 01 72 a7"), bytes.fromhex("a0 36 01 82 a7")))
        with self.assertRaises(RF100Error):
            oven.stop_outputs()
        self.assertEqual([call.args[0].hex() for call in oven._exchange.call_args_list], [
            "a03401007a62", "a0350100ba33", "a0360100bac3",
        ])


if __name__ == "__main__":
    unittest.main()
