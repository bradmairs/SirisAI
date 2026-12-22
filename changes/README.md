# Changes waiting for a number

One file per change, started with `python scripts/bump_version.py fix|feature|section "<one line>"`. Merging a change to
`main` gives its note the next version and moves it into `CHANGELOG.md`. This file stays, so the folder is never empty:
git can take an emptied folder for a renamed one, and the next branch's note would conflict.
