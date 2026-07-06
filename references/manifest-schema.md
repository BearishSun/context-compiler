# Manifest schema (Stage 1 output)

Each explorer writes exactly one file:
`<run-dir>/manifest-<slug>.json`

```json
{
  "explorer": "backend",
  "files": [
    {
      "path": "src/auth/session.py",
      "ranges": [[1, 80], [140, 210]],
      "note": "Session class definition; token refresh logic"
    },
    {
      "path": "src/auth/hooks.py",
      "note": "whole file — small, all relevant"
    },
    {
      "path": "src/legacy/old_auth.py",
      "mention_only": true,
      "note": "deprecated predecessor of session.py, superseded 2024"
    }
  ],
  "notes": [
    "Repo uses PyJWT 2.x (pyproject.toml:14)",
    "Tests: pytest, run with `make test`; representative file tests/test_session.py"
  ],
  "open_questions": [
    "Unclear whether sessions table is sharded (no migration found)"
  ]
}
```

## Field rules

| Field | Rules |
|---|---|
| `explorer` | Short slug identifying this explorer's scope. |
| `files[].path` | Repo-relative path. Must exist (the compiler warns on missing files). |
| `files[].ranges` | Array of `[start, end]` 1-based inclusive line ranges. Omit to include the WHOLE file. Be generous: whole functions/classes + a few surrounding lines. Overlaps within or across manifests are fine — the compiler merges ranges separated by ≤ 5 lines. |
| `files[].mention_only` | `true` = list path + note in the briefing without copying content. Use for files worth knowing exist but not worth the tokens. |
| `files[].note` | ONE line, factual only. What the file/range *is* ("defines X", "caller of Y at :88"), never what should be *done* with it. |
| `notes` | Repo-level facts: conventions, dependency versions, build/test commands, constraints (public API, schema, feature flags). Facts, not advice. |
| `open_questions` | Ambiguities the explorer could not resolve from code alone. Phrase as questions. |

## Anti-patterns (will be rejected in review)

- Code snippets pasted into `note` or `notes`. Reference by path:line.
- Notes containing "should", "recommend", "the fix is", "we need to" —
  explorers observe, the planner decides.
- Ranges like `[42, 42]` around a single grep hit. Include the enclosing
  function/class.
