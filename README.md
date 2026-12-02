# 🇺🇸 Green Card Priority Date Tracker / 绿卡排期追踪

**[Live website](https://zhenwei-shi.github.io/greencard-tracker/)**

A free Visa Bulletin tracker in English, Chinese and Spanish. Personal preferences
are stored in your browser. The site shows both Final Action Dates (Chart A) and
Dates for Filing (Chart B), historical changes and a heuristic forecast.

## Current architecture

- GitHub Pages hosts `index.html` and a static data snapshot.
- A Flask API reads server JSON. The frontend prefers that API and falls back to
  the website snapshot after failure or timeout. A newer snapshot can also replace
  a stale API index.
- The hourly server cron calls `scripts/run_scraper.sh`. It creates its log
  directory, prevents overlapping runs and uses the existing Python venv.
- Official State Department HTML is preferred. If blocked or stale, a validated
  [CC0 community archive](https://github.com/armanckeser/visa-bulletin-data) is used.
  Each imported bulletin records its source, pinned commit and dataset SHA-256.
- Community data includes dates but no official notice text. The page discloses
  that source and the missing notices. Official links remain available.
- `data/uscis_charts.json` is manually maintained from USCIS. An outdated choice is
  shown as unverified for a newer bulletin.
- The historical GitHub Actions scraper remains disabled by the project owner;
  deploying a repair does not require enabling it.

## Local use

Use the existing environment (requests, beautifulsoup4; Flask/Flask-CORS for the
API). Install only missing dependencies from the relevant requirements file. On
this machine prefer the registered `.local/shared-tools.ps1` adapter.

```bash
python scraper/scraper.py --history 3 --no-notify
python scraper/scraper.py --history 3 --no-notify --data-dir /tmp/bulletin-test
python scraper/scraper.py --official-only --no-notify
python -m http.server 8000
```

Source failures return nonzero and do not refresh the index timestamp. Unchanged
successful checks preserve it too. See [server recovery](scripts/README.md) for
cron installation, release validation, data backups and rollback limitations.

## Tests

```bash
python -m pytest -q -m 'not network' scraper test_frontend_logic.py
node --test test_data_loading.cjs
```

The network-marked test directly accesses the official site and can fail when
automated access is blocked. An offline fixture checks all 150 December 2026 cells
against the official State Department PDF; it does not prove future correctness.
Frontend tests execute the actual JavaScript loader.

## Sources and license

- [Official Visa Bulletin](https://travel.state.gov/content/travel/en/legal/visa-law0/visa-bulletin.html)
- [USCIS filing chart selection](https://www.uscis.gov/visabulletininfo)
- [Archive data license: CC0-1.0](https://github.com/armanckeser/visa-bulletin-data/blob/main/DATA-LICENSE)

Code is MIT. Archive test fixtures are CC0; the underlying federal bulletins are
public domain. This tool is independent of State and USCIS. Forecasts are heuristic
estimates; the official bulletin and filing chart selection need separate checks.
