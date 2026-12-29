kind: fix
- **Fuel stays out of Things.** A fuel receipt from an email, a photo or a file is kept with your receipts and adds nothing to Things. A petrol mower or a diesel generator still goes in.
- **The fuel entry from 28 December comes out of Things** the next time Things is opened. Only the entry goes: its receipt stays. Any other fuel entry is left, and marked `fuel` so SirisOS can point it out.

## Milestone
**Done** -- Fuel isn't a thing (NEXT_VERSION). `app/things/fuel.py`, asked at the one place every receipt goes through (`things.from_receipt`); receipts on `GET /siris/documents` say `fuel`, so SirisOS files them in the car log. Verified with `tests/test_fuel_not_a_thing.py`: dockets, servo snacks, a mower, a generator, a photo, and the one named entry going once with its receipt kept.
