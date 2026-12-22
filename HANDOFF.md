# Handoff: finish the pay data for `pay-per-role`

Continue this on a local machine, in a clone of this repo. Delete this file when done.

This repo may be public: do not add project names, client names, personal rates or internal notes.

## Goal

`pay-per-role` keeps its own dated market pay data and gives project estimation a rate card.
The workflow is built; the data file does not exist yet.

## Done (on `main`)

- `skills/pay-per-role/`: SKILL.md, `scripts/rates.py`, tests, references, `data/README.md`.
- Rate card `internal/rates-vN.json` connects it to estimation (shared contract, section 8). `estimate.py check` rejects an expired card.
- Pay ranges and sources stay in `skills/pay-per-role/data/`. A saved card holds only the chosen rate, dates and warnings.
- Each level has a `checked` date; after 30 days it gives no rate until researched again.
- The private proposals repo has a `CLAUDE.md` pointing at the three skills. Its older proposals and rates files stay untouched.

## Next steps

1. `git pull`, then check: `python3 scripts/validate_skills.py` and `python3 -m unittest discover -s skills/pay-per-role/tests`.
2. Open the source pages below and verify every number. The cloud session could not open them (connection reset).
3. **Decide the range rule** (still open): Iran Talent only, or with Artarasaneh included. The cloud session suggested Iran Talent for ranges and Artarasaneh noted in `sources.md`.
4. Create `skills/pay-per-role/data/pay-rates.json` from `assets/pay-rates-template.json`, and `data/sources.md` with URL and date for every number. Show the changes before writing.
5. Try it: `python3 skills/pay-per-role/scripts/rates.py skills/pay-per-role/data/pay-rates.json --card --need backend:senior --need qa:senior`
6. Commit and push.

## Draft figures (from search summaries, UNVERIFIED)

Senior monthly salary, million toman. Iran Talent is mostly asked salary, often Tehran.

| Role | Iran Talent | With Artarasaneh |
|---|---|---|
| backend | 89-117 (Python 89, C# 93, Node 109, Go 115, Java 117) | 80-165 |
| frontend (React) | 107 | 75-140 |
| mobile (cross-platform) | 73 | 73-180 |
| devops (senior + manager) | 71-96 | 71-225 (*) |
| qa | 65-85 | 58-115 (*) |
| security (network security manager) | 112 | 112-230 (*) |
| pm | 80-150 | 80-150 |
| design (mid level) | 49 | 49 |
| matching (Go) | 115 | 115 |
| blockchain | no current figure | no current figure |

(*) Artarasaneh value comes from research done around 1405/07, not from the latest search.

- CPI (Statistical Centre): Esfand 1404 = 542.3, Mehr 1405 = 761.8, Aban 1405 = 797.5.
- Free-market USD (toman): 1405-07-16 = 266,200; 1405-09-09 = 300,200; 1405-09-13 = 303,900; 1405-09-29 = 289,300.

Set each level's `ref_cpi_month` to the month its figure was measured, so inflation is not counted twice.
Constants used so far: employer factor 1.23, productive hours 138.67. Blockchain and security had `uplift` 1.15.

## Sources

- https://www.irantalent.com/blog/computer-programmer-salary/
- https://salary.irantalent.com/salary-report/ + `java-senior-salary/`, `python-django-senior-salary/`, `c-net-senior-salary/`, `react-senior-salary/`, `software-testing-senior-salary/`, `devops-sre-senior-expert-salary/`, `cross-platform-mobile-programming-senior-salary/`, `product-manager-salary/`, `network-security-manager-salary/`, `ui-ux-design-mid-level-salary/`
- https://artarasaneh.com/salary-programmers-iran
- CPI: https://www.entekhab.ir/fa/amp/news/950616 , https://www.hamshahrionline.ir/news/1091453 , https://www.mehrnews.com/news/6992806
- USD: https://snn.ir/fa/news/1500085/ , https://www.qudsonline.ir/news/1181335/ , https://www.eghtesadonline.com/fa/news/2167759
  (the 9 Azar figure needs a source link)

## Prompt to start the local session

> Read HANDOFF.md and continue: verify the source pages, show me the pay data with sources, and save it after I approve.
