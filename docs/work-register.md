# The work register: how SirisAI and SirisOS talk

SirisOS keeps the register. SirisAI drafts three kinds for it: decisions, advice, and reviews and checks. From NEXT_VERSION it also finds
decisions and advice already written in the Siris (Obsidian) notes. New learnings go to Siris notes, so none come here; SirisOS still
holds the ones it imported.

The flow: SirisAI notices something that belongs in it and drafts what it
can. SirisOS asks for the rest on Home, keeps the entry, and tells SirisAI what became of the draft.

Models: `RegisterDrafts`, `RegisterDraft` and `RegisterAnswer` in `app/hub/contract.py`. Examples:
`contracts/hub-v1/examples/register_*.json`. From SirisAI 4.138.0 (4.138.1 sent no `advice`); an older one answers 404, so show nothing then.

## Reading drafts

`GET /siris/hub/v1/register/drafts?status=waiting`, newest first (`status`: `waiting`, `completed`, `changed`, `declined`, `all`).

- `kind` and `fields`: what's known, by field name (below). Only what was really said or written.
- `missing`: fields to ask for. `optional`: fields that can stay empty or are filled in later (a review, closing it out).
- `quote`: the words it came from. `source`: `type`, `label` to show, the `date` it was noticed, and in `ref` a chat's id or a note's title.
  With `type` `note`, link to that note in Siris; `date` is then the day it was written.
- `on` is false when it's turned off; `guest_mode` is true, with no drafts, while guest mode is on.

| kind | always there | asked for (`missing`) | `optional` |
|---|---|---|---|
| `decision` | `description` | `date`, `project`, `action` | `reviewed_by`, `reviewed_date`, `closed_out` |
| `advice` | `advice` | `date`, `area`, `topic`, `person` | `sector`, `role`, `company`, `source`, `examples`, `project` |
| `review` | `topic` (what was reviewed) | `date`, `project`, `reviewer`, `outcome` | `client`, `project_stage` |

The register's own fields are SirisOS's to decide. If they change, map these names onto them, and ignore a kind or field you
don't know. More may be added here without a new contract version.

Read the list again each time rather than keeping a copy: a draft still waiting can gain a detail (the Friday debrief names the
project a chat didn't). A missing `date` means the day wasn't clear; `source.date` is a good first suggestion.

## Saying what became of it

`POST /siris/hub/v1/register/drafts/{id}` with `{"outcome", "entry_id", "fields"}`:

- `completed`: it's in the register. Send `entry_id` and the final `fields`.
- `changed`: the entry was edited later. Send `fields` again.
- `declined`: he said no, or deleted the entry.

It can be sent again, and the last one counts, so retry when SirisAI was away. 404 means the draft is gone (the last 500 answered
are kept): treat it as done. "Not now" isn't an outcome: leave the draft waiting and ask later.

SirisAI then never drafts the same thing again, whether it was completed or declined. It also knows the final wording from `fields`.

## Whose job is what

- **SirisOS does the asking.** SirisAI raises no card and sends no push for a draft, so there's one prompt.
- **SirisOS checks its register first.** SirisAI can't see imported entries or ones typed in. When a draft matches one, answer
  `completed` with that entry's id instead of asking.
- A meeting's decisions come from the minutes SirisOS sends to `/siris/hub/v1/meetings/learn`. Don't add them a second time.
- The Decision Log in Siris carries on as before.
- Drafts are work, and personal to one person: show them only to the register's owner, never to a guest, and keep them out of pushes.

## Where SirisAI notices things

Chats that have gone quiet for half an hour, the Friday debrief, decisions written down by hand (`/siris/brain/capture`, kind
`decision`) that are about work, and the decisions in meeting minutes. Reviews come from chats only.
The rules are in `app/register/notice.py`.

And from NEXT_VERSION, his Siris notes (`app/register/from_notes.py`): the Work folder, the People notes and the Decision Log's work
decisions. They're looked at every ten minutes, and a note is read again only when it has changed and been left alone for half an hour. The
first read brings what's there already, so several drafts can arrive at once: ask about a few at a time. For advice, `topic` is the note's
title. When `person` was a pronoun or missing in the note, it's in `missing`.

It's all on by default;
`SIRISAI_WORK_REGISTER=false` turns it off.
