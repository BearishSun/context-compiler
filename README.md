# Context Compiler

A [Claude Code](https://claude.com/claude-code) skill that runs large or complex coding tasks through a **four-stage, multi-model pipeline** so the expensive frontier model never wastes tokens exploring the repo or looping on tools.

**EXPLORE → MERGE → PLAN → IMPLEMENT.** Cheap models scout the codebase and record *references* to the code that matters (paths + line ranges, never the code itself). A deterministic Python script copies the referenced code **verbatim from disk** into a single briefing document. The frontier planner reads that one document and writes a complete, executable implementation plan. An Opus implementer carries the plan out.

## Why

Frontier-model cost is dominated by re-sending the full context on every tool call. Exploring a repo — grepping, reading files, backtracking — can mean dozens of such round-trips, each one paying to re-send everything seen so far. Context Compiler removes the frontier model from that loop entirely:

- **The planner makes the minimum possible number of tool calls** — a handful of sequential reads of one briefing file, plus one (rarely a few) plan writes.
- **No model ever re-emits existing repo code.** A script copies it, so the code in the briefing is exact, fast to produce, and costs zero output tokens.
- **Weak models never write instructions.** Explorers record only factual observations; deductions from a weaker model would anchor the stronger planner in the wrong direction.

## How it works

| Stage | Agent | Model | Input | Output |
|---|---|---|---|---|
| 1 · EXPLORE | `context-explorer` ×1–4 | Sonnet | task + assigned scope | `manifest-<slug>.json` — paths + line ranges + factual notes. **No code, no advice.** |
| 2 · MERGE | `briefing-merger` | Haiku | the manifests | `briefing.md` — via `compile_briefing.py`. **Script copies code verbatim.** |
| 3 · PLAN | `fable-planner` | Fable (frontier) | `briefing.md` only | `plan.md` — full implementation plan with complete code. Tools: Read + Write only. |
| 4 · IMPLEMENT | `opus-implementer` | Opus | `plan.md` | code changes + `report.md`. |

1. **EXPLORE** — Parallel Sonnet scouts each cover a slice of the repo (API, frontend, migrations, tests…). Each writes a JSON manifest that references relevant code by path and line range and records repo-level facts (dependency versions, test commands, conventions) and any unresolved `open_questions`. Explorers never copy code and never suggest a fix.

2. **MERGE** — A Haiku agent unifies near-duplicate notes across manifests, then runs `compile_briefing.py`. The script merges overlapping ranges, de-duplicates notes, copies all referenced code verbatim from disk (with original line numbers in a `   N<TAB>` gutter), stamps the git HEAD, and emits a table of contents with line offsets plus size stats. If the briefing is over budget, low-value files are demoted to `mention_only` and it re-runs.

3. **PLAN** — The frontier planner reads the single briefing document sequentially in ≤1000-line chunks — and nothing else. It writes `plan.md` with full clean code for every change, exact paths and anchor line numbers, ordered steps, tests, docs, risks, and a divergence protocol. Nothing is left for the weaker reader to decide. If the briefing is missing something essential, it replies `INSUFFICIENT CONTEXT:` with a precise list instead of guessing.

4. **IMPLEMENT** — An Opus implementer reads the plan, checks the recorded git HEAD for staleness, then executes the steps in order with per-step verification. Being Opus-class, it can bridge small gaps the briefing missed; material contradictions are escalated rather than redesigned. It finishes with a `report.md`.

## Installation

Copy the four agent definitions into your Claude Code agents directory:

```bash
# Project-scoped
cp agents/*.md .claude/agents/

# or global
cp agents/*.md ~/.claude/agents/
```

The agents pin their models in frontmatter. Edit `fable-planner.md`'s `model:` field to point at your strongest available model (e.g. `claude-fable-5`), and adjust the others to taste.

The skill itself (`SKILL.md` plus `references/` and `scripts/`) is invoked automatically by Claude Code when relevant, or you can trigger it explicitly (see below). `compile_briefing.py` requires only Python 3 — no third-party dependencies.

## Usage

Once installed, ask Claude Code to run any suitable task and mention the skill. It triggers on phrases like:

- *"Use the **context compiler** to add rate limiting to the API."*
- *"**Pack the context** and **plan with Fable, then implement** this refactor."*
- *"I want to minimize frontier-model token cost on this multi-file change."*

The main agent orchestrates all four stages for you. **Don't use it for small tasks (≤ ~2 files)** — a single agent is cheaper than the pipeline overhead.

You can also run the compiler script directly:

```bash
python3 scripts/compile_briefing.py \
  --manifest-dir .context-compiler/<run-dir> \
  --task        .context-compiler/<run-dir>/task.md \
  --out         .context-compiler/<run-dir>/briefing.md \
  --repo-root   . \
  --max-tokens  150000

python3 scripts/compile_briefing.py --help   # all options
```

## Artifacts

Every task gets its own run directory under `./.context-compiler/` so runs never collide (and a failed run can be resumed by pointing the agents back at it). **Add `.context-compiler/` to your `.gitignore`.**

```
.context-compiler/
  2026-07-04-auth-caching/       # one run directory per task
    task.md               # stage 0 — task statement (embedded in the briefing)
    manifest-<slug>.json  # stage 1 — one per explorer (references only)
    briefing.md           # stage 2 — script output, code verbatim, within budget
    plan.md [plan-N.md]   # stage 3 — planner output
    progress.md           # stage 4 — checklist + deviation log
    report.md             # stage 4 — final summary
  2026-07-05-rate-limits/        # the next task, fully separate
    ...
```

## Budgets & limits

- **Briefing budget** — default ~150k–250k tokens; the compiler prints the estimate and warns when over. Leave headroom in the planner's context for its own output.
- **Per-read chunking** — all agents read the briefing and plan in ≤1000-line chunks; dense code can exceed the harness's ~25k-token per-read cap otherwise. On a failed read, agents retry the region at smaller limits.
- **Re-plan loop** — at most one re-pack round after an `INSUFFICIENT CONTEXT` response. If still blocked, the pipeline stops and asks you.
- **Raising the cap** — Claude Code's per-read token cap can be lifted via the `MAX_MCP_OUTPUT_TOKENS` environment variable (shell or `.claude/settings.json`); when raised, chunk size can scale up proportionally to cut the planner's tool-call count.

## Repository layout

```
SKILL.md                          # skill definition + full orchestration instructions
agents/
  context-explorer.md             # stage 1 — Sonnet scout
  briefing-merger.md              # stage 2 — Haiku + script
  fable-planner.md                # stage 3 — frontier planner
  opus-implementer.md             # stage 4 — Opus implementer
references/
  manifest-schema.md              # manifest JSON format + anti-patterns
  planner-prompt.md               # verbatim planner prompt
scripts/
  compile_briefing.py             # the mechanical briefing compiler
```
