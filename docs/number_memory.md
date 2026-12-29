# Number memory - remember any number with 00-99 pegs

The **Number memory** workspace page (`?page=numbers`, sidebar under Study, `G` then `N`, command palette, All tools tile) turns any number into a remembered story using a 00-99 character + action peg table.

## Peg system

Every two-digit slot (`00` to `99`) maps to a character, an action and a two-letter initials code derived from the digit-to-letter secret code:

```
0=O  1=A  2=B  3=C  4=D  5=E  6=S  7=H  8=G  9=N
```

So `48` -> `DG` -> `david gutta` -> `Disk jockey`, and `01` -> `OA` -> `Orphan Annie` -> `playing with doll`.

The default table in `number_memory.py` contains all 100 rows transcribed from the learner's `remembering number.xlsx` sheet. The character and action spelling is kept exactly as authored because those are the learner's own memory cues. The initials all match the secret-code map.

### Encoding rules

- Numbers are stored as digit strings, never integers, so leading zeros survive (`007` stays `007`).
- Spaces, commas, dots and hyphens are allowed as visual separators and stripped before encoding.
- Digits are split left to right into two-digit pairs. A trailing odd digit becomes slot `0X` (`123` -> `12`, `03`); every chunk keeps its raw digit span so decoding returns the exact original number.
- `chunk_size` is `2`, `4`, `6` or `8` digits (default `4`). A 4-digit chunk holds two pegs (two characters and actions) in one scene; a 2-digit chunk holds one peg.
- Each chunk stores `digits` (raw span), `slot_digits`, `scene` and ordered `pairs` (`slot`, `initials`, `character`, `action`). The story skeleton links chunk scenes in order with "Picture / Next / Then / After that / Finally".
- Decoding accepts slots (`48 01`), character names (`david gutta, Orphan Annie`), all-caps initials (`DG OA`) or a pasted story/character list. Lowercase two-letter words are never decoded as initials so common words like "no" do not become pegs by accident.
- Free text decoding requires exact unique character or initials matches; ambiguous customized sets ask the learner for digits instead.

## Workspace studio

`web/numbers.js` and `web/numbers.css` implement three tabs:

1. **Peg table** - 00-99 responsive grid with search, tap-to-edit panel (character, action, initials, note), digit-letter secret code strip, peg set selector (default, custom copies or blank), rename, reset, delete, CSV/XLSX/JSON import, CSV/Excel/JSON export.
2. **Encode a number** - number input, chunk size selector, deterministic chunk cards with pegs and scenes, story card with Copy story, Play aloud (`POST /api/tts`), Save story, Save and practice, Practice this, Polish with Zivo (AI story weave job), Edit story, and a decode panel. Saved stories appear below with Open, Practice and two-step Delete.
3. **Practice** - fast local drills (number -> peg, peg -> number, digit -> letter) plus spaced-review seeding (forward, reverse or both peg cards), due/total counts from `/api/review?kind=mnemonic` and a shortcut to the Review room.

The page is registered as `numbers` in `PAGE_META` (key `N`), side navigation, command palette, shortcut list, mobile strip and the All tools gallery. Art lives in `site/assets/tools/numbers.webp`; `PAGE_ICONS` and `ZIVO_TOOL_ART` include it.

## Persistence and schema v28

`history_db.py` wave 28 adds, per tenant schema:

- `mnemonic_sets` (`id`, `name`, `is_default`, timestamps; unique partial index for the single default set)
- `mnemonic_pegs` (`set_id`, `slot` `00`-`99`, `initials`, `character`, `action`, `note`, `updated_at`, primary key `(set_id, slot)`)
- `mnemonic_stories` (`id`, `set_id`, `number`, `title`, `chunk_size`, `story`, `chunks JSONB`, `source`, timestamps)

The same wave widens the `review_items.kind` CHECK (constraint `review_items_kind_v28`) to include `mnemonic`; schema v30 adds native ETA `mnemonic_weave` support and removes the legacy tenant `jobs` table. All three tables are registered in `_EXPORT_TABLES`; `mnemonic_sets` and `mnemonic_stories` are in `_SERIAL_TABLES`, so backup, export, merge restore, retention and delete-all cover them.

`mnemonic_db.py` provides tenant-scoped CRUD and seeding:

- `ensure_default_set()` lazily creates the default set with all 100 rows (idempotent, advisory-locked, only fills missing rows so edits survive).
- `list_sets()`, `get_set()`, `create_set(name, copy_from)` (`"default"`, `"blank"`, `"default"`, or another set id), `rename_set`, `reset_set`, `delete_set` (default cannot be deleted; custom delete removes its mnemonic review cards).
- `get_pegs(set_id)`, `update_peg(set_id, slot, fields)` (initials default to the secret-code initials; edits are kept in place), `import_pegs`.
- `create_story`, `get_story`, `list_stories`, `update_story`, `delete_story` (deleting a story removes its `mstory:<id>:*` review cards).
- `seed_peg_items(set_id, direction)` seeds `kind='mnemonic'`, `card_type='mnemonic'`, `topic='Number memory'` cards with item keys `peg:<set_id>:<slot>` (number -> peg) and `pegrev:<set_id>:<slot>` (peg -> number). Re-seeding is idempotent, preserves scheduling state and refreshes prompt/payload after peg edits.
- `seed_story_items(story_id)` seeds one `scene_to_digits` card per chunk with item key `mstory:<story_id>:<idx>`.
- `workspace_snapshot()` supplies the compact `number_memory` block (digit-letter map, sets, default set pegs) used by the Pi `encode_number` tool.

## Spaced review integration

`ledger_db.py` adds `mnemonic` to `ALLOWED_KINDS`, default card type `mnemonic`, and a `_prepare_attempt` branch that calls `number_memory.grade_mnemonic_response`:

- `digit_to_peg`: prompt is the slot (`48`); accepts the character name, initials or a response containing the full character name.
- `peg_to_digit`: prompt is character, initials and action; accepts the two digits (`48`, `4 8`).
- `scene_to_digits`: prompt is the chunk scene; accepts the raw chunk digits or slot digits (`123` or `1203` for an odd trailing digit).

`public_payload` exposes only what the card prompt needs and never leaks hidden answers: `digit_to_peg` exposes only `mode` and `set_id`, `peg_to_digit` exposes `character`, `action`, `initials` but not the slot, and `scene_to_digits` exposes character/action pairs without slots or digits. `review_queue_ext`, forecast, leech/relearn and the typed review room in `web/features/ledger.js` work for these cards automatically; the Review room renders a typed mnemonic card with input, Check and feedback (with the reveal sentence from the item explanation). Review works for guests too because guest schemas run the same migrations.

## API routes (`feature_mnemonics.py`, PRIORITY 45)

All paths are tenant-scoped; guests are allowed (AI weaving reports unavailable honestly).

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/mnemonics` | sets, default set id, digit-letter map, capabilities |
| GET | `/api/mnemonics/capabilities` | AI weave availability, TTS availability, chunk sizes, limits |
| GET | `/api/mnemonics/pegs?set=<id>` | set summary + full 00-99 peg list |
| GET | `/api/mnemonics/stories?limit=60` | saved stories (without chunks) |
| GET | `/api/mnemonics/stories/<id>` | one story with chunks |
| GET | `/api/mnemonics/export?set=<id>&format=csv\|xlsx\|json` | download peg table |
| POST | `/api/mnemonics/encode` | `{number, chunk_size?, set_id?}` -> deterministic chunks + story |
| POST | `/api/mnemonics/decode` | `{text}` or `{pegs:[...]}` + optional `set_id` -> slots + digits |
| POST | `/api/mnemonics/sets` | create set (`name`, `copy_from`) |
| POST | `/api/mnemonics/sets/<id>/import` | JSON `{pegs:[...]}` import |
| POST | `/api/mnemonics/sets/<id>/import?filename=x` | raw CSV/TSV/XLSX/JSON upload (2 MB max) |
| POST | `/api/mnemonics/sets/<id>/seed` | `{direction: forward\|reverse\|both}` peg cards to review |
| POST | `/api/mnemonics/stories` | `{number, chunk_size?, title?, story?, study?}` save story |
| POST | `/api/mnemonics/stories/<id>/study` | seed one card per chunk |
| POST | `/api/mnemonics/stories/<id>/weave` | queue AI story polish job (202) |
| PATCH | `/api/mnemonics/sets/<id>` | `{name}` or `{reset:true}` |
| PATCH | `/api/mnemonics/pegs/<set>/<slot>` | edit character, action, initials, note |
| PATCH | `/api/mnemonics/stories/<id>` | edit title or story text |
| DELETE | `/api/mnemonics/sets/<id>` | delete custom set and its review cards |
| DELETE | `/api/mnemonics/stories/<id>` | delete story and its review cards |

CSV/XLSX import accepts a header row (`Decimal, Initial, Character, Action, Note`, with aliases like `slot`, `number`, `name`, `scene`) or headerless rows in that order. Excel `.xlsx` parsing and writing are stdlib-only (`zipfile` + `ElementTree`, inline strings), verified by round-trip tests.

## AI story weaving

- `number_memory.SYSTEM`, `build_weave_prompt`, `parse_weave_reply` define the isolated tool-free Pi weaver turn (untrusted `PEG_PLAN` delimiter block, strict JSON `{title, story}`, 12-4000 characters, dash cleanup).
- `tutor_harness.py` adds `MNEMONIC_SYSTEM_FILE`, `set_mnemonic_system_prompt`, `pi_mnemonic_available` and `run_mnemonic_weaver` (serialized with `_MNEMONIC_LOCK`, timeout/cancel support).
- `tutor_app.py` writes `number_memory.SYSTEM` at startup and exposes `run_mnemonic_weaver` for job handlers.
- `studio_jobs.py` adds the `mnemonic_weave` native ETA handler (`zivo.studio.mnemonic_weave`, registered by `eta.handlers.io`). The handler builds the prompt, calls Pi through `call_runner`, parses the reply and updates the saved story with `source='ai'`. The deterministic story remains if weaving is unavailable or fails.

## Chat integration

- `learning_blocks.py` adds study block type `mnemonic` (`STUDY_TYPES`, `_normalize_mnemonic`, prompt instructions + Choosing rule). Blocks carry `number`, `chunk_size`, `chunks` (digits, scene, pairs), `story` and `digit_letters`. Invalid or missing chunks fall back to deterministic encoding over any provided pegs, so a block always round-trips.
- `history_db.py` adds `mnemonic` to `BLOCK_TYPES` and `LIBRARY_LABELS` (+ `_block_library_item` preview/meta), so chat mnemonics show in the Study library and export/copy.
- `web/index.html` adds `lbBuildMnemonic` to `LB_BUILDERS` (chunk cards, peg chips, story, Copy story, Play aloud, Save and practice, Open Number memory), plain-text and HTML export branches, and library type order/labels.
- `harness/extensions/zivo-tools.ts` adds `encode_number` (deterministic JS encoder reading the `number_memory` snapshot so Pi receives the learner's exact pegs and returns chunks/story JSON) and `save_mnemonic` (queues a `create_mnemonic` action). `zivo_chat_tools.py` adds `create_mnemonic` action handling, snapshot field `number_memory`, valid page `numbers` and tool result card opening the Number memory page.
- `tutor_app.py` SYSTEM prompt documents both tools and `web/index.html` maps `create_mnemonic` to the numbers art.

## Tests

- `test_mnemonics.py` (15 tests): default table/initials, leading zeros + odd digits, custom pegs, decode, grading modes, CSV/JSON/XLSX round-trip, weave parser, mnemonic block normalizer + parser, route CRUD/import/export, stories + study seeding, peg seed + forward/reverse grading + public payload safety + peg edit preservation, weave route + job handler, capabilities/404s.
- `test_schema_migrations.py` covers wave 28 tables, widened `review_items_kind_v28` (accepts `mnemonic`) and registry coverage.
- `test_zivo_chat_tools.py` covers the new Pi tools (`encode_number` output, `save_mnemonic` action spool) and `create_mnemonic` action (signed-in + guest block).
- `test_learning_blocks.py` and `test_history_db.py` update the study type/library type lists for `mnemonic`.
- `qa_numbers.js` **22/22** in headless Chrome: page shell, peg edit/reset, set create/delete, encode/decode, story save/practice/open, mocked weave polling, story edit/delete, drills, review seeding, 390 px dark layouts across all three tabs, zero console errors or failed requests.
