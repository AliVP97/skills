"""Salary range for one role and level, in toman (CPI-indexed) and USD (rolling average).

Usage:
    python3 rates.py <pay-rates.json> --list
    python3 rates.py <pay-rates.json> <role> <level>

Each level row stores its range at its own reference date (ref_cpi_month), so inflation is
counted once, from that date to the latest CPI index.
"""
import json
import sys

LEVELS = ("junior", "mid", "senior", "lead")


def money(value):
    return f"{value:,.0f}"


def cpi_factor(data, ref_month):
    cpi = data["cpi"]
    latest = max(cpi)
    if ref_month not in cpi:
        return None, latest
    return cpi[latest] / cpi[ref_month], latest


def usd_average(data):
    quotes = data["usd_quotes"]
    window = data["constants"]["usd_window_points"]
    chosen = quotes[-window:]
    avg = sum(q["toman"] for q in chosen) / len(chosen)
    jump = quotes[-1]["toman"] / quotes[0]["toman"] - 1
    return avg, len(chosen), jump


def list_roles(data):
    for role, entry in data["roles"].items():
        levels = [lv for lv in LEVELS if entry.get(lv)]
        print(f"{role}: {', '.join(levels) or 'no data'}")


def show_range(data, role, level):
    entry = data["roles"].get(role)
    if entry is None:
        raise SystemExit(f"error: unknown role '{role}'. Run with --list.")
    row = entry.get(level)
    if not row:
        raise SystemExit(f"error: no data for {role} / {level}")

    c = data["constants"]
    conv = c["employer_factor"] / c["productive_hours_month"]
    uplift = entry.get("uplift", 1)
    warnings = []

    print(f"{role} / {level}")
    print(f"source: {row['source']}")

    toman = row.get("toman_monthly_range")
    if toman:
        ref = row.get("ref_cpi_month")
        factor, latest = cpi_factor(data, ref) if ref else (None, None)
        if factor is None:
            factor = 1
            label = f"not indexed: reference CPI '{ref or 'not set'}' is missing from cpi"
            warnings.append(f"{role}/{level}: toman range is not inflation-adjusted (add CPI for {ref or 'its month'})")
        else:
            label = f"CPI {ref} → {latest}, factor {factor:.4f}"
        lo, hi = toman[0] * factor, toman[1] * factor
        print(f"\ntoman ({label}):")
        print(f"  monthly: {money(lo)} – {money(hi)} toman")
        print(f"  hourly:  {money(lo * conv * uplift)} – {money(hi * conv * uplift)} toman")

    usd_range = row.get("usd_monthly_range")
    if usd_range:
        avg, used, jump = usd_average(data)
        lo, hi = usd_range[0] * avg, usd_range[1] * avg
        print(f"\nusd (rolling average of {used} point(s): {money(avg)} toman):")
        print(f"  monthly: {money(lo)} – {money(hi)} toman")
        print(f"  hourly:  {money(lo * conv * uplift)} – {money(hi * conv * uplift)} toman")
        if used < c["usd_window_points"]:
            warnings.append(f"only {used} dollar point(s); the window needs {c['usd_window_points']}")
        if abs(jump) > c["usd_jump_threshold"]:
            warnings.append(f"dollar moved {jump:+.1%} across the points; prices need review")

    if toman and usd_range:
        t_mid = (toman[0] + toman[1]) / 2 * factor
        u_mid = (usd_range[0] + usd_range[1]) / 2 * avg
        warnings.append(f"toman and usd midpoints differ by {u_mid / t_mid - 1:+.0%}")
    if not toman and not usd_range:
        warnings.append("no toman or usd range for this row")

    for w in warnings:
        print(f"\nWARNING: {w}")


def main():
    args = sys.argv[1:]
    if not args or len(args) not in (2, 3):
        print(__doc__)
        return 1
    data = json.load(open(args[0], encoding="utf-8"))
    if args[1] == "--list":
        list_roles(data)
    else:
        show_range(data, args[1], args[2])
    return 0


if __name__ == "__main__":
    sys.exit(main())
