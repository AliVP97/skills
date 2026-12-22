"""Salary range for one role and level, in toman (CPI-indexed) and USD (rolling average).

Usage:
    python3 rates.py <pay-rates.json> --list
    python3 rates.py <pay-rates.json> <role> <level>
    python3 rates.py <pay-rates.json> --card --need backend:senior --need design:mid \
        [--anchor toman|usd|mid] [--today YYYY-MM-DD] [--out internal/rates-v1.json]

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
REQUIRED_CONSTANTS = ("employer_factor", "productive_hours_month", "usd_window_points", "usd_jump_threshold")
DEFAULT_DIVERGENCE = 0.25


class RateError(Exception):
    """Bad or missing input; the message is meant for the user."""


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
        raise RateError(f"cpi has no index for {ref_month}; add it with its source to pay-rates.json and facts.md")
    latest = max(cpi)
    return cpi[latest] / cpi[ref_month], latest


def usd_stats(data):
    """Rolling average of the last N quotes, how many were used, and the jump from the base point."""
    quotes = sorted(data["usd_quotes"], key=lambda q: q["date"])
    if not quotes:
        raise RateError("usd_quotes is empty; add dated free-market dollar points (with sources in facts.md)")
    c = data["constants"]
    chosen = quotes[-c["usd_window_points"]:]
    avg = sum(q["toman"] for q in chosen) / len(chosen)

    notes = []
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
    return avg, len(chosen), jump, notes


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
        avg, used, jump, notes = usd_stats(data)
        lo, hi = (v * avg * uplift for v in usd)
        out["usd"] = {
            "label": f"rolling average of {used} point(s): {money(avg)} toman",
            "monthly": (lo, hi),
            "hourly": (lo * to_hourly, hi * to_hourly),
        }
        out["notes"].extend(notes)
        u_mid = (lo + hi) / 2
        if used < c["usd_window_points"]:
            out["warnings"].append(f"only {used} dollar point(s); the window needs {c['usd_window_points']}")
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


def build_card(data, needs, anchor, today):
    """Rate card for the roles a project needs. A bad row becomes an item with `error`, not a crash."""
    days = data["constants"].get("card_valid_days", DEFAULT_CARD_DAYS)
    card = {
        "kind": "rate-card",
        "created": today.isoformat(),
        "valid_until": (today + timedelta(days=days)).isoformat(),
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
        for key in ("toman", "usd"):
            if key in result:
                item[f"{key}_hourly"] = [round(v) for v in result[key]["hourly"]]
        item["rate"], reason = pick_rate(result, anchor)
        if reason and anchor is not None:
            item["error"] = reason
        item["warnings"] = result["warnings"]
        card["items"].append(item)
    return card


def render_card(card):
    lines = [f"rate card {card['created']} (valid until {card['valid_until']}), anchor: {card['anchor'] or 'pending'}"]
    for it in card["items"]:
        head = f"{it['role']}/{it['level']}"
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
    parser.add_argument("--today", help="card date, YYYY-MM-DD (default: today)")
    parser.add_argument("--out", help="write the card as JSON here; never overwrites an existing file")
    args = parser.parse_args(argv)

    if args.card:
        bad = [n for n in args.need if ":" not in n]
        if not args.need or bad:
            parser.error("--card needs at least one --need role:level")
    elif not args.list and not (args.role and args.level):
        parser.error("give <role> <level>, --list, or --card")
    try:
        data = load(args.rates_file)
        if args.card:
            try:
                today = date.fromisoformat(args.today) if args.today else date.today()
            except ValueError:
                raise RateError(f"bad --today '{args.today}' (use YYYY-MM-DD)")
            card = build_card(data, args.need, args.anchor, today)
            if args.out:
                out = Path(args.out)
                if out.exists():
                    raise RateError(f"{out} already exists; write the next version number instead of overwriting")
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(json.dumps(card, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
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
