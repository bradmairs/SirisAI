kind: feature

- Siris hands SirisOS the pictures in your notes, so a note opened in SirisOS shows them instead of a paperclip and a file name.
- Only pictures in your notes folder can be asked for: nothing hidden or deleted, and nothing outside it.
- Lighter checks on GitHub: Linux only, and checks that already passed on a change aren't run again after it's merged.

## Milestone
The pictures in Siris notes, for SirisOS (NEXT_VERSION). `GET /siris/brain/picture?name=` finds an embed (`![[photo.jpg]]`) by its path or name as Obsidian does, with `SecondBrainClient.picture`. Verified by `tests/test_note_pictures.py`: names, paths, moved files, and refusing paths outside the vault, deleted notes' pictures, links out and SVGs.
