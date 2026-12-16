# Pi diagram harness

Zivo uses [Pi](https://pi.dev) — a minimal terminal coding-agent harness — as her **diagram illustrator**. The tutor model writes the lesson and a rough SVG; Pi redraws the diagram through a real write → check → look → fix loop, then the backend validates it before showing it.

## Install

Requires Node.js ≥ 22.19 and Google Chrome (the checker and previews use headless Chrome). Node modules are not committed.

```bash
cd harness
npm install --ignore-scripts --no-audit --no-fund
```

Pi 1.10.0 is pinned in `package.json`. It uses Pi's built-in `opencode-go` provider; `diagram_harness.py` reads the local OpenCode Go key from `~/.local/share/opencode/auth.json` and injects it as `OPENCODE_API_KEY` only into the child process.

## Files

- `skills/diagram/SKILL.md` — `diagram-design` art direction: 480×300 canvas (480×340 tall allowed), 21-unit text floor, ink/slate + cobalt/amber palette, seven layout archetypes, flat fills, one idea, 4–7 elements.
- `skills/diagram/references/archetypes.md` — coordinate blueprints for comparisons, processes, anatomy, timelines, decisions, cause→effect chains, small graphs.
- `skills/diagram/references/worked-examples.md` — two complete validated SVGs (stack vs queue; why ice floats) with design notes.
- `prompts/diagram_artist.md` — the operating brief appended to Pi's system prompt for every illustration run: read `request.md`, write `diagram.svg`, run the checker, view `preview.png`, fix, reply `done`.
- `skills/diagram/scripts/check_diagram.py` — structural check via `learning_blocks.validate_diagram`, real browser geometry (headless Chrome, 1000px stage): text outside margin, text overlaps, text crossing a rectangle edge, tiny text, shapes outside viewBox, plus root contract. `--png OUT.png` renders a 1000px preview; `--json` for machine output; exit 0/1/2.
- `skills/diagram/scripts/test_check_diagram.py` — 13 Chrome-backed tests with good/bad fixtures. `fixtures/` holds them; `fixtures/good_preview.png` is a sample render.
- `package.json` / `package-lock.json` — Pi + lockfile.
- `agent/models.json` — tracked overlay on Pi's built-in `opencode-go` provider: pins `x-opencode-session: zivo-pi-diagram-cache` so Pi's static system prompt stays in OpenCode Go's prompt cache across illustration runs. `agent/auth.json` and `agent/models-store.json` are runtime files and ignored.

`node_modules/` and `work/` are runtime artifacts and git-ignored. Illustration runs are serialized in a fixed `work/current` directory (same cwd + same static prompt every run), which is what makes Pi's prefix cache reusable.

## How a run works

`diagram_harness.generate_diagram(question, explanation, quiz, rough_svg, raw_reply)` creates a temp workspace with `request.md`, then launches:

```text
pi --agent-dir harness/agent --no-session --no-mcp --no-extensions --no-context-files \
   --no-prompt-templates --no-themes --offline --print \
   --provider opencode-go --model deepseek-v4.1-flash --thinking max \
   --tools read,write,edit,bash --no-skills --skill harness/skills/diagram \
   --append-system-prompt harness/prompts/diagram_artist.md "<illustrator request>"
```

It reads `diagram.svg`, runs `learning_blocks.validate_diagram`, and returns the validated SVG. In Zivo's server this runs in a background thread (`/api/chat` returns a `diagram_job` id immediately; `GET /api/diagram_job?id=…` serves the result), so voice/text replies are not held up by the illustrator. If Pi fails or times out, the valid rough LLM SVG (if any) is the fallback. Runs are serialized by `RUN_LOCK` so Pi keeps the same working directory and stable static prompt for provider prompt-cache reuse.

## Environment

- `ZIVO_PI_DIAGRAM=0` — turn off the Pi illustrator (raw LLM diagrams only).
- `ZIVO_PI_THINKING` — Pi thinking level; default `max` (quality is the only priority).
- `ZIVO_PI_TIMEOUT` — seconds per illustration; default `0` = no timeout at all. The brief gives Pi no token, time or tool-call budget and asks it to revise until gallery-worthy.
- `ZIVO_PI_MODEL`, `ZIVO_PI_PROVIDER` — default `deepseek-v4.1-flash` on `opencode-go`.

## Manual check

```bash
cd ..   # repo root
.venv/bin/python harness/skills/diagram/scripts/check_diagram.py harness/skills/diagram/scripts/fixtures/good.svg --json
.venv/bin/python harness/skills/diagram/scripts/test_check_diagram.py
```

The first command runs the structural + geometry checker on a known-good SVG fixture and prints JSON metrics. To run a full generative pass:

```bash
.venv/bin/python diagram_harness.py "Why does ice float?" "Ice is less dense than water because hydrogen bonds lock molecules into an open crystal lattice."
```
