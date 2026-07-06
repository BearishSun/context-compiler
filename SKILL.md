---
name: context-compiler
description: Cost-optimized four-stage pipeline for large or complex coding tasks that keeps the expensive frontier model (Fable) away from repo exploration and tool loops. Sonnet explorers gather file references (paths + line ranges only, never code); a script copies the referenced code verbatim into one briefing document; the frontier planner reads that single document in 1500-line chunks and writes a full implementation plan with complete code; an Opus implementer executes it. Use this skill whenever the user mentions "context compiler", "briefing doc", "pack the context", "plan with Fable then implement", wants to minimize frontier-model token costs, or asks for any multi-file feature/refactor where planning and execution should use different models.
---

# Context Compiler

**EXPLORE → MERGE → PLAN → IMPLEMENT.** The frontier planner never explores
the repo and never loops on tools. Its only input is one briefing file; its
only output is one plan (rarely, a few plan files). Everything else runs on
cheap models — and the code itself is moved around by a *script*, never
streamed through a model, so it is verbatim, fast, and free.

## Why each rule exists

Frontier-model cost is dominated by re-sending context on every tool call.
So: (a) the planner makes the minimum possible number of tool calls — just
the sequential reads of the briefing and one-or-few plan writes; (b) no
model ever outputs existing repo code (a script copies it); (c) weak models
never write instructions that would anchor the strong planner.

## Model roles

| Stage | Agent | Model | Emits |
|---|---|---|---|
| 1 EXPLORE | `context-explorer` ×1–4 | sonnet | manifest JSON: paths + line ranges + factual notes. **No code, no advice.** |
| 2 MERGE | `briefing-merger` | haiku | runs `scripts/compile_briefing.py` → `briefing.md`. **Script copies code verbatim.** |
| 3 PLAN | `fable-planner` | fable | `plan.md` (≤1000 lines/file). Tools: Read + Write only. |
| 4 IMPLEMENT | `opus-implementer` | opus | code changes + `report.md`. |

Agent definitions with pinned models are in `agents/`. Install by copying
into `.claude/agents/` (project) or `~/.claude/agents/` (global). Edit the
planner's `model:` to your strongest available model (e.g. `claude-fable-5`).

## Budgets & hard limits

- **Briefing:** default budget 250k tokens (leave headroom in the planner's
  context for its own output). The compiler script prints the estimate;
  the merger demotes low-value files if over.
- **Per-read limit:** all agents read `briefing.md` / plan files in chunks
  of **≤ 1000 lines** via Read `offset`/`limit` — dense code can exceed the
  harness's 25k-token per-read cap at 1000 lines. On a failed read, retry
  the region at 750, 500, then 250. If the user has raised the harness cap via
  the `MAX_MCP_OUTPUT_TOKENS` env var (see Cost notes), chunk size may be
  raised proportionally.
- **Plan files:** ≤ 1000 lines each; strongly prefer exactly one (every
  extra Write is a full context send for the planner).
- **Re-plan loop:** max 1 re-pack round after an `INSUFFICIENT CONTEXT`
  response. If the planner is still blocked, stop and ask the user.

## Orchestration (main agent)

All artifacts live in `./.context-compiler/` (gitignore it).

### 0. Set up
Create a fresh run directory so tasks never collide:
`RUN_DIR=.context-compiler/<YYYY-MM-DD>-<short-task-slug>` (e.g.
`.context-compiler/2026-07-04-auth-caching`; append `-2`, `-3`, … if the
name already exists). Every artifact for this task lives under `$RUN_DIR`,
and every subagent prompt must state the concrete `$RUN_DIR` path — agent
files refer to it as `<run-dir>`. Prior runs are left untouched, which
also means a failed run can be resumed by pointing agents at its existing
directory.

Write the task description to `$RUN_DIR/task.md` — the user's
request plus any constraints from the conversation, verbatim where
possible. This gets embedded at the top of the briefing; it is the only
task statement the planner ever sees, so make it complete.

### 1. EXPLORE (parallel Sonnet scouts)
Decide the explorer split from the task's apparent scope — do NOT
pre-explore the repo yourself:
- Single-subsystem task → 1 explorer.
- Task naming distinct areas (e.g. API + frontend + migrations, or
  core + tests/docs) → one explorer per area, max 4, launched in parallel.
- Overlapping scopes are fine; the compiler de-duplicates ranges.

Spawn each `context-explorer` with: the task text, its assigned scope, a
slug, the run directory (manifest goes to `$RUN_DIR/manifest-<slug>.json`), and a
pointer to `references/manifest-schema.md` in this skill directory.
Explorers reference code by path + line range only; they never copy code
and never write recommendations (see agent file for the full rules).

### 2. MERGE (Haiku + script)
Spawn `briefing-merger` with this skill's directory path, the run
directory, and the token budget. It unifies near-duplicate notes across
manifests, then runs:

```
python3 <skill-dir>/scripts/compile_briefing.py \
  --manifest-dir $RUN_DIR \
  --task $RUN_DIR/task.md \
  --out $RUN_DIR/briefing.md \
  --repo-root . --max-tokens 150000
```

The script merges overlapping ranges, de-duplicates, copies all referenced
code **verbatim from disk** with original line numbers in a `   N<TAB>`
gutter, stamps the git HEAD, and emits a table of contents with briefing
line offsets plus size stats (lines / est. tokens / 1000-line chunk
count). If over budget, the merger demotes large low-value entries to
`mention_only` in the manifests and re-runs (≤ 2 passes).

### 3. PLAN (frontier model, one shot)
Spawn `fable-planner`. Its prompt = the verbatim contents of
`references/planner-prompt.md` + the concrete run directory + total line
count from the merger's report. It reads the briefing sequentially in
≤1000-line chunks, then writes `$RUN_DIR/plan.md` (index + `plan-N.md` parts only if a single
file can't fit). The plan contains **full clean code** for every change
(gutter stripped), exact paths, anchors with original line numbers,
step-by-step order, tests, docs, risks, and a divergence protocol — no
decisions left for the weaker reader.

If the planner returns `INSUFFICIENT CONTEXT:` with a list: re-run ONE
targeted explorer for just the missing items (append a new
`manifest-addendum.json`), re-run the merger, re-invoke the planner. One
round only.

### 4. IMPLEMENT (Opus)
Spawn `opus-implementer` with the run directory. It reads the plan in
≤1000-line chunks, checks
the recorded git HEAD for staleness, executes steps in order with
per-step verification into `progress.md`, bridges *small* gaps the
briefing missed (that's why it's Opus), escalates material contradictions
instead of redesigning, preserves the planner's documentation verbatim,
and finishes with `report.md`. Relay that report to the user.

Optional cheap pre-flight: before Stage 4, a quick sonnet pass can verify
every path in the plan exists and steps don't contradict stated
constraints. Skip it for small plans.

## Artifacts

One sub-folder per task; nothing is ever overwritten by the next run:

```
.context-compiler/
  2026-07-04-auth-caching/     # $RUN_DIR for one task
    task.md              # stage 0 — task statement (embedded in briefing)
    manifest-<slug>.json # stage 1 — one per explorer (references only)
    briefing.md          # stage 2 — script output, code verbatim, ≤ budget
    plan.md [plan-N.md]  # stage 3 — planner output, ≤1000 lines per file
    progress.md          # stage 4 — checklist + deviation log
    report.md            # stage 4 — final summary
  2026-07-05-rate-limits/      # next task, fully separate
    ...
```

## Reference files

- `references/manifest-schema.md` — manifest JSON format + anti-patterns.
  Explorers must read it before writing.
- `references/planner-prompt.md` — verbatim planner prompt.
- `scripts/compile_briefing.py` — the mechanical briefing compiler.
  Run `python3 scripts/compile_briefing.py --help` for options.

## Cost notes

- Prompt caching makes the planner's sequential chunk-reads mostly cache
  hits — the expensive part is each chunk entering context once, which is
  unavoidable and exactly the budget the briefing cap controls.
- The explorers' transcripts are throwaway; never paste manifests or the
  briefing into the main conversation.
- Don't use this pipeline for small tasks (≤ ~2 files); a single agent is
  cheaper than the pipeline overhead.
- **Raising the per-read cap:** Claude Code's ~25k-token tool-output cap
  is configurable via the `MAX_MCP_OUTPUT_TOKENS` environment variable
  (set it in the shell or under `"env"` in `.claude/settings.json`). It is
  documented for MCP tool outputs, and users report it also lifts the Read
  tool's file-content limit; the Read limit is otherwise hardcoded at
  25,000. If the user has set it (e.g. 100000), read chunks can be scaled
  up (e.g. 4000 lines) to cut the planner's tool-call count.
