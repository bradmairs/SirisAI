kind: feature

- Toothbrushing from Apple Health is kept, for the "electric toothbrush at least 80% of nights" goal in SirisOS.
- Only a brush at night counts: from 5pm, and until 4am, which is still the night before. Twice in a night is one night.
- The SirisOS iPhone app sends it from version 0.22.0.

## Milestone

**Done** -- Brushing at night (NEXT_VERSION). `auto_export.brushed_night` turns Apple Health's toothbrushing into `brushed_night` (1) on the day its evening began, in `GET /siris/hub/v1/health/days`. Verified by `tests/test_toothbrushing.py`.
