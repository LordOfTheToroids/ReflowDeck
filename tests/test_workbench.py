import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from paste_catalog import PasteIdentityRequired, find_pastes, load_bundled_catalog, load_catalog, read_paste_csv, save_import
from rf100 import Oven, READ_TEMPERATURE, RF100Error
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

    def test_exact_chip_quik_part_numbers_resolve_to_the_right_alloy(self):
        profiles = load_bundled_catalog()
        for part, threshold, peak in (
            ("SMD291AX50T3", 183, 235),
            ("SMD291SNL50T3", 217, 249),
            ("TS391SNL10", 217, 249),
            ("TS391LT10", 138, 165),
        ):
            with self.subTest(part=part):
                exact = find_pastes(profiles, part)[0]
                self.assertEqual(exact["part"], part)
                self.assertEqual(exact["threshold_c"], threshold)
                self.assertEqual(max(temperature for _, temperature in exact["curve"]), peak)
        self.assertEqual(find_pastes(profiles, "Chipquick TS391SNL10")[0]["part"], "TS391SNL10")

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

    def test_stop_recovers_a_session_that_ignores_fresh_link(self):
        wire = Mock()
        wire.write.side_effect = len
        wire.read.side_effect = [bytes.fromhex(value) for value in (
            "a1 38 02 00 26 a3 b4", "a0 34 01 e2 a6", "a0 35 01 72 a7", "a0 36 01 82 a7", "06 42 3f",
        )]
        serial_module = SimpleNamespace(Serial=Mock(return_value=wire), EIGHTBITS=8, PARITY_NONE="N", STOPBITS_ONE=1)
        with patch.dict(sys.modules, {"serial": serial_module}):
            with Oven("test", recover_link=True) as oven:
                oven.stop_outputs()
        self.assertEqual(wire.write.call_args_list[0].args[0], READ_TEMPERATURE)
        self.assertEqual(wire.write.call_count, 5)
        wire.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
