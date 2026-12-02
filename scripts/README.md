# Server scraper recovery

The API is managed separately by `greencard-api.service`. Install this cron entry
after reviewing and deploying the code; do not redirect outside the runner:

```cron
0 * * * * /usr/bin/bash /home/ubuntu/greencard-tracker/scripts/run_scraper.sh
```

The runner creates `logs/` before redirecting, loads the existing `.env` without
printing it, uses the existing `venv/bin/python`, holds an exclusive `flock`, and
returns the scraper's real exit code. The three-month window catches missed months
after downtime. A busy lock exits zero without launching another scraper.

For an isolated acceptance run (no email), use:

```bash
bash scripts/run_scraper.sh --no-notify --data-dir /tmp/greencard-candidate-data
tail -50 logs/scraper.log
```

Preserve `.env`, `venv/`, existing cron entries, API service configuration and a copy
of `data/` before a production release. Roll back the deployed commit, restore the
saved data and cron together if needed; the Flask API does not require a restart
for JSON updates. Never use `git clean` on the server.

Source failures and validation failures return 2 without rebuilding the index.
Each JSON is replaced atomically and the index is published last. A multi-file
write is not a filesystem transaction: interruption can leave some complete month
files updated before the index; restore the backup before replaying such a failure.

Official HTML remains preferred. When it is blocked or stale, the scraper uses
the CC0 data compilation from [visa-bulletin-data](https://github.com/armanckeser/visa-bulletin-data).
Its code is MIT, its `data/` and `raw/` are CC0 (`DATA-LICENSE`). Each run pins the
repository commit and records the dataset SHA-256. It does not execute upstream
code or fetch credentials. Four complete tables, real dates and unique cells are
required; malformed or stale data is rejected. Use `--official-only` to disable
this fallback. This archive is maintained by a third party and may stop updating.

The archived data contains dates but no bulletin notices. The UI discloses that
limitation and directs readers to the official bulletin. USCIS monthly filing
chart selection is a separate manually verified file; outdated selections are
displayed as unverified, never carried forward as the current month's choice.

The December 2026 fixture was checked against the official State Department PDF,
including all 150 cells, on 2026-12-01. See `scraper/fixtures/` for source and license.
