kind: feature

- Ask how your week is looking and SirisAI answers from SirisOS Health's "Your week, together" card: recovery, training, sleep and body measurements, and what stands out across them.
- New tool `health_week`. SirisOS does the sums by rules; SirisAI only reads them. It's private health data, so it never goes to a cloud model, and guests can't ask for it.
- Once this is running, the card in SirisOS shows **Ask SirisAI about it**.

## Milestone

**Done** -- Your week, together, in chat (NEXT_VERSION). `HealthWeekTool` reads SirisOS's `GET /api/v1/health/week` with the service key and passes on its words; in `PRIVATE_TOOLS`. Needs the SirisOS release with that card, and says so on an older one. Verified by `tests/test_health_week.py`.
