# Working on SirisAI

## Versions: a note with every change

SirisAI was released as **1.0.0**. Versions are **Section.Feature.Fix**
(Brad's rule since 2026-11-22). A PR **doesn't pick its number**: it brings
a note, and the number is given on `main` after the merge (Brad's choice,
2026-12-23), so two sessions can't claim the same one.

- **Fix** (+0.0.1): a fix or a minor change, such as a tweak, a setting,
  a small tool, docs, or tests. `python scripts/bump_version.py fix "<one line>"`
- **Feature** (+0.1.0): a new feature or a bigger upgrade, such as a new
  integration or behaviour people will notice. `python scripts/bump_version.py feature "<one line>"`
- **Section** (+1.0.0): only for a significant new area, like Health was.
  `python scripts/bump_version.py section "<one line>"`

The script starts `changes/<name>.md`; add bullets there if one line isn't
enough. Don't edit `app/__init__.py`'s version or `CHANGELOG.md`. Write
`NEXT_VERSION` where the change mentions its own version. Each part counts
on its own and never rolls over (4.9.0 plus a feature is 4.10.0), so a
whole-number change always means a new section. One note per PR, by the size
of its largest change. After the merge, `.github/workflows/release.yml`
numbers it, writes the changelog section and README milestone, tags
`v<version>` and publishes the GitHub release, then starts the Docker image.
Never tag by hand. (The history before 2026-11-22 was renumbered; each
CHANGELOG section notes its old number.)

## GitHub checks: light, and on Linux only

**Only light Linux checks on GitHub** (Brad's rule, 2026-12-31: don't use its free limit up too fast). `ubuntu` machines only,
never macOS, Windows or a larger runner; Apple builds stay on Xcode Cloud. Don't repeat a check: main skips the ones the same
files passed in their pull request (`scripts/ci_tested.sh`). Run
the suite here first, so one push is enough. The fault tests (`faults.yml`) run weekly: don't start them after
each release, only for a change to how an outside service is read.

## Merging: automatic

Merge your own PRs to `main` yourself, without asking, once CI is green
on the current head and there's no conflict. Use a squash merge, titled
"<summary> (#<number>)". Bring the note
before merging. Don't merge when CI is red, a review asks for changes, or the
PR touches something the user asked to approve first.

## The SirisOS iPhone and Watch apps (Brad's rule since 2026-12-06)

SirisOS has native apps (`bradmairs/SirisOS---Apple`), and Brad wants improvements on the server and the apps alike,
whichever session makes them. The apps talk only to SirisOS, never to SirisAI. When a change here adds something
people see in SirisOS (a card, an answer, an action), and the session has the SirisOS repo, add a line for it under
"For the app" in SirisOS's `docs/apple-app.md` (as part of that SirisOS PR). The SirisOS Apple session brings it to the app.

## Conventions

- Each feature gets a milestone describing what it does and how it was
  verified: write it under `## Milestone` in the change's note, without a
  number. It joins the numbered list in `README.md` on `main`.
- Run the full suite before pushing: `python -m pytest -q`. Better, turn on
  the pre-push hook once per clone (`git config core.hooksPath .githooks`):
  it runs `scripts/check.sh`, which clears bytecode caches, checks the hub
  contract schema and runs the suite on Python 3.12 (CI's version) when
  it's installed. The suite shares one
  SQLite database across tests, so a test that needs tables should take
  the `client` fixture. Run a single file after `tests/test_api.py`, or it
  will fail on missing tables.
- The hub contract (`/siris/hub/v1`) is shared with SirisOS. After changing
  `app/hub/contract.py`, run `python -m app.hub.contract` and
  `HUB_WRITE_EXAMPLES=1 pytest tests/test_hub_examples.py`. Removing or
  retyping a field is a v2.
- `deploy/` runs SirisAI and SirisOS together; keep it working when
  settings or ports change.

## Siris: record what you build (Brad's standing instruction)

Siris is Brad's second brain, the private repo `bradmairs/Siris-Second-Brain`, and his manual for rebuilding everything. When a session in this repo builds, changes, deploys or retires a feature, record it in Siris before finishing, without being asked:

- Follow `plugins/siris-brain/skills/learn/SKILL.md` in that repo. In a cloud session, attach it first (owner `bradmairs`, repo `Siris-Second-Brain`, push access). Always write through its engine (`tools/brain.py learn`), never by editing notes directly, then commit and push.
- Add to this app's note, **"SirisAI"**, so it gets a dated update instead of a duplicate.
- Capture what changed and why, the version, how to deploy or update it, the settings that matter (names only), and lessons learned. Never write secrets.
- End your reply with one line, e.g. `🧠 Siris learned: [[SirisAI]] (updated)`.
