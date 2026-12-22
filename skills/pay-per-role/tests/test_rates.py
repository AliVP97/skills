"""Run: python3 -m unittest discover -s skills/pay-per-role/tests"""
from pathlib import Path
import copy
import json
import sys
import tempfile
from datetime import date
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import rates  # noqa: E402

BASE = {
    "constants": {
        "employer_factor": 1.2,
        "productive_hours_month": 100,
        "usd_window_months": 3,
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
                "checked": "1405-09-01",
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

    def test_usd_months_count_once_however_many_quotes(self):
        quotes = [{"date": "1405-07-01", "toman": 100}, {"date": "1405-08-01", "toman": 103},
                  {"date": "1405-09-01", "toman": 106}, {"date": "1405-09-08", "toman": 106}]
        s = rates.usd_stats(data(usd_quotes=quotes))
        self.assertAlmostEqual(s["average"], 103)
        self.assertEqual(s["months"], 3)

    def test_usd_window_widens_when_the_dollar_swings_across_a_year(self):
        quotes = [{"date": d, "toman": t} for d, t in (
            ("1404-09-01", 999), ("1404-11-01", 60), ("1404-12-01", 80), ("1405-01-01", 100),
            ("1405-02-01", 110), ("1405-03-01", 120))]
        s = rates.usd_stats(data(usd_quotes=quotes))
        self.assertEqual(s["months"], 6)
        self.assertEqual(s["months_with_data"], 5)  # 1404-10 has none; 1404-09 is outside
        self.assertAlmostEqual(s["average"], (60 + 80 + 100 + 110 + 120) / 5)

    def test_usd_old_quotes_stay_out_and_thin_window_warns(self):
        quotes = [{"date": "1404-01-01", "toman": 1}, {"date": "1405-09-01", "toman": 100}]
        r = rates.compute(data(usd_quotes=quotes), "backend", "senior")
        self.assertAlmostEqual(r["usd"]["monthly"][0], 1 * 100 * 1.5)
        self.assertTrue(any("only" in w and "months" in w for w in r["warnings"]))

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

    def test_null_cpi_values_are_ignored(self):
        d = copy.deepcopy(BASE)
        d["cpi"]["1405-09"] = None
        self.assertAlmostEqual(rates.cpi_factor(d, "1404-12")[0], 1.2)

    def test_card_without_anchor_has_null_rates_and_a_warning(self):
        card = rates.build_card(BASE, ["backend:senior"], None, date(2026, 12, 1))
        self.assertIsNone(card["items"][0]["rate"])
        self.assertTrue(card["warnings"])
        self.assertEqual(card["created"], "1405-09-10")
        self.assertEqual(card["valid_until"], "1405-10-10")

    def test_card_anchor_picks_midpoint_rounded(self):
        t = rates.build_card(BASE, ["backend:senior"], "toman", date(2026, 12, 1))["items"][0]
        u = rates.build_card(BASE, ["backend:senior"], "usd", date(2026, 12, 1))["items"][0]
        m = rates.build_card(BASE, ["backend:senior"], "mid", date(2026, 12, 1))["items"][0]
        self.assertEqual(t["rate"], round(sum(t["toman_hourly"]) / 2, -3))
        self.assertEqual(u["rate"], round(sum(u["usd_hourly"]) / 2, -3))
        self.assertEqual(m["rate"], round((sum(t["toman_hourly"]) / 2 + sum(u["usd_hourly"]) / 2) / 2, -3))

    def test_card_bad_row_does_not_stop_other_rows(self):
        card = rates.build_card(BASE, ["backend:senior", "ghost:lead"], "toman", date(2026, 12, 1))
        self.assertIn("error", card["items"][1])
        self.assertIsNotNone(card["items"][0]["rate"])

    def test_card_anchor_without_matching_range_is_an_error_row(self):
        d = copy.deepcopy(BASE)
        d["roles"]["backend"]["senior"]["usd_monthly_range"] = None
        item = rates.build_card(d, ["backend:senior"], "usd", date(2026, 12, 1))["items"][0]
        self.assertIsNone(item["rate"])
        self.assertIn("no usd range", item["error"])

    def test_card_cli_writes_once_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp) / "r.json", Path(tmp) / "internal" / "rates-v1.json"
            src.write_text(json.dumps(BASE))
            args = [str(src), "--card", "--need", "backend:senior", "--anchor", "toman", "--today", "1405-09-10", "--out", str(out)]
            self.assertEqual(rates.main(args), 0)
            self.assertEqual(json.loads(out.read_text())["kind"], "rate-card")
            self.assertEqual(rates.main(args), 1)

    def test_jalali_conversion_known_dates_and_roundtrip(self):
        self.assertEqual(rates.gregorian_to_jalali(date(2026, 3, 21)), (1405, 1, 1))
        self.assertEqual(rates.parse_jalali("۱۴۰۵/۰۸/۱۱"), rates.jalali_to_gregorian(1405, 8, 11))
        day = date(2020, 1, 1)
        for _ in range(3000):
            self.assertEqual(rates.parse_jalali(rates.format_jalali(day)), day)
            day = date.fromordinal(day.toordinal() + 1)
        with self.assertRaises(rates.RateError):
            rates.parse_jalali("1405-07-31")  # Mehr has 30 days

    def test_legacy_flat_file_becomes_a_rate_card(self):
        with tempfile.TemporaryDirectory() as tmp:
            old, out = Path(tmp) / "rates-v3.json", Path(tmp) / "rates-v4.json"
            old.write_text(json.dumps({"_note": "n", "backend": {"rate": 1371000, "source": "s"}, "pm": {"rate": 5}}))
            self.assertEqual(rates.main(["-", "--legacy", str(old), "--today", "1405-08-11", "--out", str(out)]), 0)
            card = json.loads(out.read_text())
            self.assertEqual(card["anchor"], "legacy")
            self.assertEqual([i["role"] for i in card["items"]], ["backend", "pm"])
            self.assertEqual(card["items"][0]["rate"], 1371000)
            self.assertEqual(card["created"], "1405-08-11")

    def test_stale_or_undated_pay_range_gets_no_rate(self):
        for checked in ("1405-05-01", None):
            d = copy.deepcopy(BASE)
            d["roles"]["backend"]["senior"]["checked"] = checked
            item = rates.build_card(d, ["backend:senior"], "toman", date(2026, 12, 1))["items"][0]
            self.assertIsNone(item["rate"])
            self.assertIn("research it again", item["error"])

    def test_saved_card_carries_no_pay_ranges_or_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "rates-v1.json"
            card = rates.build_card(BASE, ["backend:senior"], "toman", date(2026, 12, 1))
            rates.write_card(card, out)
            item = json.loads(out.read_text())["items"][0]
            self.assertFalse(set(item) & set(rates.PRIVATE_ITEM_KEYS))
            self.assertIsNotNone(item["rate"])
            self.assertEqual(item["data_checked"], "1405-09-01")


if __name__ == "__main__":
    unittest.main()
