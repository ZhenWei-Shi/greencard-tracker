# December 2026 conformance fixture

`archive-2026-12.json` is the December slice of the CC0 dataset:
https://github.com/armanckeser/visa-bulletin-data/blob/1396841e95ca646568f7fcb504902fb3f027c255/data/visa_bulletin.json

Upstream data license: CC0-1.0, https://github.com/armanckeser/visa-bulletin-data/blob/1396841e95ca646568f7fcb504902fb3f027c255/DATA-LICENSE

`2026-12-expected.json` records all 150 cells transcribed from the official bulletin
tables (State Department, public domain) and checked on 2026-12-01:
https://travel.state.gov/content/dam/visas/Bulletins/visabulletin_December2026_vF.pdf

The official PDF's four table values agree with the archived dataset. This test
verifies this one snapshot and the conversion, not future upstream correctness.
The upstream `EB5_UNRESERVED_I5_R5` label here denotes the printed combined
unreserved row, including C5/T5/I5/R5; it is deliberately mapped to `EB5` and is
not silently dropped. Duplicate aliases in the same month are rejected.
