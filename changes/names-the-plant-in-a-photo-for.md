kind: feature

- **Names the plant in a photo**, for SirisOS's new Plants page: what it looks like, how sure it is, what else it could be, how thirsty that kind of plant is, the light it likes and a tip.
- The photo is read by the vision model on your own machine (SIRISAI_VISION_MODEL) and isn't kept by SirisAI. It's a guess to check, and SirisOS says so.
- `POST /siris/plants/identify` (a photo). No new settings.

## Milestone

**Done** -- Plants named from a photo (NEXT_VERSION). `POST /siris/plants/identify` takes a photo and returns the vision model's guess (`app/plants/identify.py`): name, botanical name, how sure, other possibilities, thirst (dry, low, medium or high), light and a tip. Anything the model gets wrong (a thirst it wasn't offered, a missing name) is left out rather than passed on, and a photo with no plant says so. SirisOS works out the watering from it. Verified: `tests/test_plants.py` (a photo named, bad answers left out, no plant, no vision model, a model that's down).
