"""Run: python3 -m unittest discover -s skills/pay-per-role/tests"""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import rates  # noqa: E402

BASE = {
    "constants": {
        "employer_factor": 1.2,
        "productive_hours_month": 100,
        "usd_window_points": 3,
        "usd_jump_threshold": 0.10,
        "divergence_threshold": 0.25,
        "usd_base_date": "2026-01",
    },
    "cpi": {"1404-12": 100.0, "1405-06": 120.0},
    "usd_quotes": [
        {"date": "2026-03", "toman": 130000},
        {"date": "2026-01", "toman": 100000},
        {"date": "2026-02", "toman": 110000},
    ],
    "roles": {
        "backend": {
            "uplift": 1.5,
            "senior": {
                "ref_cpi_month": "1404-12",
                "toman_monthly_range": [100, 200],
                "usd_monthly_range": [1, 2],
                "source": "test",
            },
        }
    },
}


def data(**patch):
    d = copy.deepcopy(BASE)
    for key, value in patch.items():
        d[key] = value
    return d


class RatesTest(unittest.TestCase):
    def test_toman_index_uplift_and_hourly(self):
        r = rates.compute(BASE, "backend", "senior")
        self.assertAlmostEqual(r["toman"]["monthly"][0], 100 * 1.2 * 1.5)
        self.assertAlmostEqual(r["toman"]["hourly"][0], 100 * 1.2 * 1.5 * 1.2 / 100)

    def test_usd_average_uses_sorted_window(self):
        r = rates.compute(BASE, "backend", "senior")
        self.assertAlmostEqual(r["usd"]["monthly"][0], 1 * 113333.3333 * 1.5, places=2)

    def test_jump_measured_from_base_date_not_first_quote(self):
        r = rates.compute(BASE, "backend", "senior")  # 130000 / 100000 = +30%
        self.assertTrue(any("+30.0%" in w for w in r["warnings"]))

    def test_missing_base_date_falls_back_with_note(self):
        d = copy.deepcopy(BASE)
        d["constants"]["usd_base_date"] = None
        r = rates.compute(d, "backend", "senior")
        self.assertTrue(r["notes"])

    def test_divergence_only_above_threshold(self):
        d = copy.deepcopy(BASE)
        d["constants"]["divergence_threshold"] = 1e9
        r = rates.compute(d, "backend", "senior")
        self.assertFalse(any("differ" in w for w in r["warnings"]))
        self.assertIn("gap", r)

    def test_empty_usd_quotes_is_a_clear_error(self):
        with self.assertRaisesRegex(rates.RateError, "usd_quotes is empty"):
            rates.compute(data(usd_quotes=[]), "backend", "senior")

    def test_missing_reference_cpi_stops(self):
        d = copy.deepcopy(BASE)
        d["roles"]["backend"]["senior"]["ref_cpi_month"] = "1400-01"
        with self.assertRaisesRegex(rates.RateError, "no index for 1400-01"):
            rates.compute(d, "backend", "senior")

    def test_unknown_role_level_and_missing_source(self):
        with self.assertRaises(rates.RateError):
            rates.compute(BASE, "nope", "senior")
        with self.assertRaises(rates.RateError):
            rates.compute(BASE, "backend", "lead")
        d = copy.deepcopy(BASE)
        d["roles"]["backend"]["senior"]["source"] = ""
        with self.assertRaisesRegex(rates.RateError, "no source"):
            rates.compute(d, "backend", "senior")

    def test_missing_level_argument_exits_cleanly(self):
        with self.assertRaises(SystemExit):
            rates.main(["x.json", "backend"])


if __name__ == "__main__":
    unittest.main()
