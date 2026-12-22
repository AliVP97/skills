"""Salary range for one role and level, in toman (CPI-indexed) and USD (rolling average).

Usage:
    python3 rates.py <pay-rates.json> --list
    python3 rates.py <pay-rates.json> <role> <level>
    python3 rates.py <pay-rates.json> --card --need backend:senior --need design:mid \
        [--anchor toman|usd|mid] [--today 1405-08-11] [--out internal/rates-v1.json]
    python3 rates.py - --legacy <old-rates-vN.json> --today 1405-08-11 --out internal/rates-v4.json

Dates are Jalali (1405-08-11), like the rest of the workspace. `--legacy` (pass `-` instead of a
pay-rates.json) converts an old flat rates file (role -> {rate, source}) into a rate card so earlier projects keep working.

`--card` writes the rate card that project-estimation-assistant reads in its roles step
(see the shared contract). The anchor is the user's decision: without --anchor every
`rate` stays null and the card says the anchor is pending.

Each level row stores its range at its own reference month (ref_cpi_month), so inflation is
counted once, from that month to the latest CPI index. The role's `uplift` multiplies both
monthly and hourly figures; the employer factor and productive hours only turn a monthly
salary into an hourly rate.
"""
import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

LEVELS = ("junior", "mid", "senior", "lead")
REQUIRED_CONSTANTS = ("employer_factor", "productive_hours_month", "usd_jump_threshold")
DEFAULT_DIVERGENCE = 0.25
# Dollar window in calendar months; it widens when the rate swings more than the threshold.
DEFAULT_USD_MONTHS = 3
DEFAULT_USD_MAX_MONTHS = 6
DEFAULT_USD_VOLATILITY = 0.15


class RateError(Exception):
    """Bad or missing input; the message is meant for the user."""


G_DAYS = (0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)
DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def gregorian_to_jalali(day):
    """(jy, jm, jd) for a datetime.date; standard arithmetic algorithm, no dependency."""
    gy, gm, gd = day.year, day.month, day.day
    gy2 = gy + 1 if gm > 2 else gy
    days = 355666 + 365 * gy + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400 + gd + G_DAYS[gm - 1]
    jy = -1595 + 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        return jy, 1 + days // 31, 1 + days % 31
    return jy, 7 + (days - 186) // 30, 1 + (days - 186) % 30


def jalali_to_gregorian(jy, jm, jd):
    jy += 1595
    days = -355668 + 365 * jy + (jy // 33) * 8 + ((jy % 33) + 3) // 4 + jd
    days += (jm - 1) * 31 if jm < 7 else (jm - 7) * 30 + 186
    gy = 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        days -= 1
        gy += 100 * (days // 36524)
        days %= 36524
        if days >= 365:
            days += 1
    gy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        gy += (days - 1) // 365
        days = (days - 1) % 365
    gd = days + 1
    leap = (gy % 4 == 0 and gy % 100 != 0) or gy % 400 == 0
    month_len = (0, 31, 29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
    gm = 1
    while gm < 13 and gd > month_len[gm]:
        gd -= month_len[gm]
        gm += 1
    return date(gy, gm, gd)


def parse_jalali(text):
    """'1405-08-11' (Latin or Persian digits, '/' allowed) -> datetime.date."""
    clean = str(text).translate(DIGITS).strip().replace("/", "-")
    try:
        jy, jm, jd = (int(part) for part in clean.split("-"))
        day = jalali_to_gregorian(jy, jm, jd)
    except (ValueError, IndexError):
        raise RateError(f"bad Jalali date '{text}' (use 1405-08-11)")
    if gregorian_to_jalali(day) != (jy, jm, jd):
        raise RateError(f"'{text}' is not a real Jalali date")
    return day


def format_jalali(day):
    return "%04d-%02d-%02d" % gregorian_to_jalali(day)


def money(value):
    return f"{value:,.0f}"


def load(path):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise RateError(f"cannot read {path}: {exc}")
    for section in ("constants", "cpi", "usd_quotes", "roles"):
        if section not in data:
            raise RateError(f"{path}: missing section '{section}'")
    missing = [k for k in REQUIRED_CONSTANTS if k not in data["constants"]]
    if missing:
        raise RateError(f"{path}: missing constants: {', '.join(missing)}")
    return data


def cpi_factor(data, ref_month):
    """Latest CPI divided by the CPI of the reference month. Stops if either is missing."""
    cpi = {k: v for k, v in data["cpi"].items() if v is not None}
    if not cpi:
        raise RateError("cpi is empty; add the Statistical Centre indices to pay-rates.json")
    if not ref_month:
        raise RateError("this level has a toman range but no ref_cpi_month")
    if ref_month not in cpi:
        raise RateError(f"cpi has no index for {ref_month}; add it with its source to pay-rates.json and sources.md")
    latest = max(cpi)
    return cpi[latest] / cpi[ref_month], latest


def month_index(text):
    """'1405-08-11' -> a running month number, so windows can cross a year."""
    year, month = str(text).split("-")[:2]
    return int(year) * 12 + int(month) - 1


def usd_window(quotes, months):
    """Quotes of the last `months` calendar months, counted back from the latest quote."""
    first = month_index(quotes[-1]["date"]) - months + 1
    return [q for q in quotes if month_index(q["date"]) >= first]


def usd_stats(data):
    """Average dollar over a calendar-month window, plus the jump from the base point.

    Each month counts once (its quotes are averaged first), so a week with many quotes does not
    pull the result. The window is `usd_window_months`; if the quotes in it swing more than
    `usd_volatility_threshold` ((max - min) / mean), it widens to `usd_window_max_months`.
    """
    quotes = sorted(data["usd_quotes"], key=lambda q: q["date"])
    if not quotes:
        raise RateError("usd_quotes is empty; add dated free-market dollar points (with sources in sources.md)")
    c = data["constants"]
    months = c.get("usd_window_months", DEFAULT_USD_MONTHS)
    chosen = usd_window(quotes, months)
    values = [q["toman"] for q in chosen]
    swing = (max(values) - min(values)) / (sum(values) / len(values))

    notes = []
    if swing > c.get("usd_volatility_threshold", DEFAULT_USD_VOLATILITY):
        longer = max(months, c.get("usd_window_max_months", DEFAULT_USD_MAX_MONTHS))
        if longer > months:
            notes.append(f"dollar swung {swing:.0%} in {months} months; averaging {longer} months instead")
            months, chosen = longer, usd_window(quotes, longer)

    by_month = {}
    for q in chosen:
        by_month.setdefault(month_index(q["date"]), []).append(q["toman"])
    avg = sum(sum(v) / len(v) for v in by_month.values()) / len(by_month)

    base_date = c.get("usd_base_date")
    base = next((q for q in quotes if q["date"] == base_date), None) if base_date else None
    if base is None:
        base = chosen[0]
        notes.append(
            "usd_base_date "
            + ("does not match any quote" if base_date else "is not set")
            + f"; the jump is measured from {base['date']}, the oldest point in the window"
        )
    jump = quotes[-1]["toman"] / base["toman"] - 1
    return {"average": avg, "months": months, "months_with_data": len(by_month), "jump": jump, "notes": notes}


def list_roles(data):
    lines = []
    for role, entry in data["roles"].items():
        levels = [lv for lv in LEVELS if entry.get(lv)]
        lines.append(f"{role}: {', '.join(levels) or 'no data'}")
    return lines


def compute(data, role, level):
    """Return the figures for one role and level as a dict (no printing)."""
    entry = data["roles"].get(role)
    if entry is None:
        raise RateError(f"unknown role '{role}'. Run with --list.")
    row = entry.get(level)
    if not row:
        raise RateError(f"no data for {role} / {level}")
    if not row.get("source"):
        raise RateError(f"{role} / {level} has no source; a level without a dated source is not used")

    c = data["constants"]
    to_hourly = c["employer_factor"] / c["productive_hours_month"]
    uplift = entry.get("uplift", 1)
    out = {"role": role, "level": level, "source": row["source"], "warnings": [], "notes": []}

    toman = row.get("toman_monthly_range")
    t_mid = None
    if toman:
        factor, latest = cpi_factor(data, row.get("ref_cpi_month"))
        lo, hi = (v * factor * uplift for v in toman)
        out["toman"] = {
            "label": f"CPI {row['ref_cpi_month']} -> {latest}, factor {factor:.4f}",
            "monthly": (lo, hi),
            "hourly": (lo * to_hourly, hi * to_hourly),
        }
        t_mid = (lo + hi) / 2

    usd = row.get("usd_monthly_range")
    u_mid = None
    if usd:
        stats = usd_stats(data)
        avg, jump = stats["average"], stats["jump"]
        lo, hi = (v * avg * uplift for v in usd)
        out["usd"] = {
            "label": f"{stats['months']}-month average: {money(avg)} toman",
            "monthly": (lo, hi),
            "hourly": (lo * to_hourly, hi * to_hourly),
        }
        out["notes"].extend(stats["notes"])
        u_mid = (lo + hi) / 2
        if stats["months_with_data"] < stats["months"]:
            out["warnings"].append(
                f"dollar quotes cover only {stats['months_with_data']} of {stats['months']} months in the window"
            )
        if abs(jump) > c["usd_jump_threshold"]:
            out["warnings"].append(f"dollar moved {jump:+.1%} since the base point; prices need review")

    if t_mid and u_mid:
        gap = u_mid / t_mid - 1
        out["gap"] = gap
        if abs(gap) > c.get("divergence_threshold", DEFAULT_DIVERGENCE):
            out["warnings"].append(
                f"toman and usd midpoints differ by {gap:+.0%}; the user decides which anchor sets the price"
            )
    if not toman and not usd:
        out["warnings"].append("no toman or usd range for this row")
    return out


def render(result):
    lines = [f"{result['role']} / {result['level']}", f"source: {result['source']}"]
    for key, title in (("toman", "toman"), ("usd", "usd")):
        block = result.get(key)
        if block:
            lines += [
                "",
                f"{title} ({block['label']}):",
                f"  monthly: {money(block['monthly'][0])} - {money(block['monthly'][1])} toman",
                f"  hourly:  {money(block['hourly'][0])} - {money(block['hourly'][1])} toman",
            ]
    if "gap" in result:
        lines += ["", f"anchor gap (usd vs toman midpoint): {result['gap']:+.0%}"]
    lines += [f"\nnote: {n}" for n in result["notes"]]
    lines += [f"\nWARNING: {w}" for w in result["warnings"]]
    return "\n".join(lines)


ANCHORS = ("toman", "usd", "mid")
DEFAULT_CARD_DAYS = 30
DEFAULT_DATA_DAYS = 30
# Pay ranges and sources stay in the pay-data file; a card saved into a project never carries them.
PRIVATE_ITEM_KEYS = ("toman_hourly", "usd_hourly", "source")
ROUND_TO = 1000


def midpoint(pair):
    return (pair[0] + pair[1]) / 2


def pick_rate(result, anchor):
    """One hourly rate (toman) from the chosen anchor, or (None, reason)."""
    if anchor is None:
        return None, "anchor not chosen yet"
    mids = {k: midpoint(result[k]["hourly"]) for k in ("toman", "usd") if k in result}
    if anchor == "mid":
        if len(mids) < 2:
            return None, "anchor 'mid' needs both a toman and a usd range"
        value = sum(mids.values()) / 2
    elif anchor in mids:
        value = mids[anchor]
    else:
        return None, f"no {anchor} range for this level"
    return round(value / ROUND_TO) * ROUND_TO, None


def staleness(data, row, today):
    """Why a level's pay range can no longer be trusted, or None. Pay ranges move fast here."""
    days = data["constants"].get("data_valid_days", DEFAULT_DATA_DAYS)
    if not row.get("checked"):
        return "pay range has no 'checked' date; research it again before using it"
    age = (today - parse_jalali(row["checked"])).days
    if age > days:
        return f"pay range was checked {age} days ago (limit {days}); research it again"
    return None


def build_card(data, needs, anchor, today):
    """Rate card for the roles a project needs. A bad row becomes an item with `error`, not a crash."""
    days = data["constants"].get("card_valid_days", DEFAULT_CARD_DAYS)
    card = {
        "kind": "rate-card",
        "created": format_jalali(today),
        "valid_until": format_jalali(today + timedelta(days=days)),
        "anchor": anchor,
        "currency": "toman",
        "unit": "hour",
        "items": [],
        "warnings": [],
    }
    if anchor is None:
        card["warnings"].append("anchor not chosen: show both ranges to the user and ask which anchor sets the price")
    for need in needs:
        role, _, level = need.partition(":")
        item = {"role": role, "level": level, "rate": None}
        try:
            result = compute(data, role, level)
        except RateError as exc:
            item["error"] = str(exc)
            card["items"].append(item)
            continue
        item["source"] = result["source"]
        row = data["roles"][role][level]
        item["data_checked"] = row.get("checked")
        stale = staleness(data, row, today)
        for key in ("toman", "usd"):
            if key in result:
                item[f"{key}_hourly"] = [round(v) for v in result[key]["hourly"]]
        item["rate"], reason = pick_rate(result, anchor)
        if reason and anchor is not None:
            item["error"] = reason
        item["warnings"] = result["warnings"]
        if stale:
            item["rate"], item["error"] = None, stale
        card["items"].append(item)
    return card


def convert_legacy(path, created):
    """Old flat file (role -> {rate, source, ...}) as a rate card. Level and anchor are unknown, so say so."""
    try:
        with open(path, encoding="utf-8") as handle:
            old = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise RateError(f"cannot read {path}: {exc}")
    card = {
        "kind": "rate-card", "created": format_jalali(created),
        "valid_until": format_jalali(created + timedelta(days=DEFAULT_CARD_DAYS)),
        "anchor": "legacy", "currency": "toman", "unit": "hour", "items": [],
        "warnings": ["converted from an old rates file: levels and anchor are unknown; "
                     "check the inflation base month for double counting before reusing"],
    }
    if old.get("_note"):
        card["note"] = old["_note"]
    for role, row in old.items():
        if isinstance(row, dict) and isinstance(row.get("rate"), (int, float)):
            card["items"].append({"role": role, "level": None, "rate": row["rate"],
                                  "source": row.get("source", ""), "warnings": []})
    if not card["items"]:
        raise RateError(f"{path} has no role with a numeric 'rate'")
    return card


def write_card(card, out):
    out = Path(out)
    if out.exists():
        raise RateError(f"{out} already exists; write the next version number instead of overwriting")
    out.parent.mkdir(parents=True, exist_ok=True)
    slim = dict(card, items=[{k: v for k, v in item.items() if k not in PRIVATE_ITEM_KEYS} for item in card["items"]])
    out.write_text(json.dumps(slim, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def render_card(card):
    lines = [f"rate card {card['created']} (valid until {card['valid_until']}), anchor: {card['anchor'] or 'pending'}"]
    for it in card["items"]:
        head = f"{it['role']}/{it['level'] or '?'}"
        if "error" in it and "source" not in it:
            lines.append(f"- {head}: ERROR {it['error']}")
            continue
        parts = [f"{k}: {money(it[k + '_hourly'][0])}-{money(it[k + '_hourly'][1])}" for k in ("toman", "usd") if k + "_hourly" in it]
        rate = money(it["rate"]) if it["rate"] is not None else "null"
        lines.append(f"- {head}: rate {rate} toman/h ({'; '.join(parts)})" + (f" [{it['error']}]" if "error" in it else ""))
        lines += [f"    WARNING: {w}" for w in it["warnings"]]
    lines += [f"WARNING: {w}" for w in card["warnings"]]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Role pay rates (CPI-indexed toman and USD-anchored).")
    parser.add_argument("rates_file", help="path to pay-rates.json")
    parser.add_argument("role", nargs="?", help="role name, e.g. backend")
    parser.add_argument("level", nargs="?", choices=LEVELS, help="junior, mid, senior or lead")
    parser.add_argument("--list", action="store_true", help="list roles and the levels that have data")
    parser.add_argument("--card", action="store_true", help="build the rate card for --need role:level items")
    parser.add_argument("--need", action="append", default=[], metavar="ROLE:LEVEL", help="a role and level the project needs")
    parser.add_argument("--anchor", choices=ANCHORS, help="the user's chosen anchor for the card's single rate")
    parser.add_argument("--today", help="card date, Jalali 1405-08-11 (default: today)")
    parser.add_argument("--legacy", metavar="OLD_RATES_JSON", help="convert an old flat rates file into a rate card")
    parser.add_argument("--out", help="write the card as JSON here; never overwrites an existing file")
    args = parser.parse_args(argv)

    if args.legacy:
        if not args.today or not args.out:
            parser.error("--legacy needs --today (the date the old rates were made) and --out")
    elif args.card:
        bad = [n for n in args.need if ":" not in n]
        if not args.need or bad:
            parser.error("--card needs at least one --need role:level")
    elif not args.list and not (args.role and args.level):
        parser.error("give <role> <level>, --list, or --card")
    try:
        if args.legacy:
            card = convert_legacy(args.legacy, parse_jalali(args.today))
            write_card(card, args.out)
            print(render_card(card))
            return 0
        data = load(args.rates_file)
        if args.card:
            today = parse_jalali(args.today) if args.today else date.today()
            card = build_card(data, args.need, args.anchor, today)
            if args.out:
                write_card(card, args.out)
            print(render_card(card))
        elif args.list:
            print("\n".join(list_roles(data)))
        else:
            print(render(compute(data, args.role, args.level)))
    except RateError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
