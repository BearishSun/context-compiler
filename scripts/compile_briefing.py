#!/usr/bin/env python3
"""
compile_briefing.py — mechanically assemble a briefing document from
explorer manifests.

All code sections are copied VERBATIM from disk by this script. No model
ever outputs the code, so it is exact, fast, and costs zero output tokens.

Usage:
  python3 compile_briefing.py \
      --manifest-dir .context-compiler \
      --task .context-compiler/task.md \
      --out .context-compiler/briefing.md \
      [--repo-root .] [--max-tokens 150000] [--gap 5]

Reads every `manifest-*.json` in --manifest-dir. Manifest schema is
documented in references/manifest-schema.md. In short:

  {
    "explorer": "backend",
    "files": [
      {"path": "src/auth/session.py", "ranges": [[1, 80], [140, 210]],
       "note": "Session class definition; token refresh logic"},
      {"path": "src/auth/hooks.py", "note": "whole file, small"},
      {"path": "src/legacy/old_auth.py", "mention_only": true,
       "note": "deprecated predecessor, not needed in full"}
    ],
    "notes": ["Auth uses PyJWT 2.x (see pyproject.toml:14)"],
    "open_questions": ["Unclear if sessions table is sharded"]
  }

Behavior:
  * Entries for the same path from different manifests are merged.
  * Overlapping / adjacent ranges (gap <= --gap lines) are unioned.
  * Exact-duplicate notes and questions are removed.
  * Missing ranges => whole file. mention_only => path + note only.
  * Code is emitted with original line numbers in the standard
    `   N\t` gutter format, inside 4-backtick fences (so code that
    itself contains ``` cannot break the document).
  * A table of contents with briefing line offsets is generated so a
    reader consuming the file in fixed-size chunks can navigate.
  * Prints stats (lines, est. tokens, 1000-line chunk count) to stdout
    and embeds them in the briefing header.

Exit code 0 always (budget overrun is a warning, not an error), so the
orchestrator can decide what to do.
"""

import argparse
import glob
import json
import math
import os
import subprocess
import sys
import time

CHUNK_LINES = 1000  # read-chunk size used by planner/implementer agents
TOKENS_PER_BYTE = 1 / 3.7  # rough estimate for code+prose


def eprint(*a):
    print(*a, file=sys.stderr)


def load_manifests(manifest_dir):
    paths = sorted(glob.glob(os.path.join(manifest_dir, "manifest-*.json")))
    if not paths:
        eprint(f"ERROR: no manifest-*.json files found in {manifest_dir}")
        sys.exit(1)
    files = {}          # path -> {"ranges": [...], "whole": bool, "mention": bool, "notes": [..]}
    notes, questions, explorers, warnings = [], [], [], []
    for mp in paths:
        try:
            with open(mp, "r", encoding="utf-8") as f:
                m = json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            warnings.append(f"Could not parse manifest {mp}: {e}")
            continue
        explorers.append(m.get("explorer", os.path.basename(mp)))
        for entry in m.get("files", []):
            p = entry.get("path")
            if not p:
                warnings.append(f"{mp}: file entry with no path skipped")
                continue
            p = os.path.normpath(p)
            rec = files.setdefault(p, {"ranges": [], "whole": False,
                                       "mention": False, "notes": []})
            if entry.get("mention_only"):
                rec["mention"] = True
            elif entry.get("ranges"):
                for r in entry["ranges"]:
                    try:
                        s, e = int(r[0]), int(r[1])
                        if s > e:
                            s, e = e, s
                        rec["ranges"].append((max(1, s), e))
                    except (TypeError, ValueError, IndexError):
                        warnings.append(f"{mp}: bad range {r!r} for {p}")
            else:
                rec["whole"] = True
            note = (entry.get("note") or "").strip()
            if note and note not in rec["notes"]:
                rec["notes"].append(note)
        for n in m.get("notes", []):
            n = n.strip()
            if n and n not in notes:
                notes.append(n)
        for q in m.get("open_questions", []):
            q = q.strip()
            if q and q not in questions:
                questions.append(q)
    return files, notes, questions, explorers, warnings


def merge_ranges(ranges, gap):
    """Union overlapping/adjacent ranges (adjacent = gap <= `gap` lines)."""
    if not ranges:
        return []
    ranges = sorted(ranges)
    merged = [list(ranges[0])]
    for s, e in ranges[1:]:
        if s <= merged[-1][1] + gap + 1:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return [tuple(r) for r in merged]


def lang_hint(path):
    ext = os.path.splitext(path)[1].lstrip(".").lower()
    return {
        "py": "python", "js": "javascript", "jsx": "jsx", "ts": "typescript",
        "tsx": "tsx", "rb": "ruby", "go": "go", "rs": "rust", "java": "java",
        "kt": "kotlin", "c": "c", "h": "c", "cpp": "cpp", "hpp": "cpp",
        "cs": "csharp", "php": "php", "sh": "bash", "bash": "bash",
        "yml": "yaml", "yaml": "yaml", "json": "json", "toml": "toml",
        "md": "markdown", "sql": "sql", "html": "html", "css": "css",
        "scss": "scss", "swift": "swift", "proto": "proto",
    }.get(ext, "")


def read_file_lines(repo_root, path, warnings):
    full = os.path.join(repo_root, path)
    try:
        with open(full, "r", encoding="utf-8", errors="replace") as f:
            return f.read().splitlines()
    except OSError as e:
        warnings.append(f"Could not read {path}: {e}")
        return None


def render_code_block(lines, start, end, path):
    """Verbatim code with original line numbers in a `   N\t` gutter."""
    out = ["````" + lang_hint(path)]
    for i in range(start - 1, min(end, len(lines))):
        out.append(f"{i + 1:>6}\t{lines[i]}")
    out.append("````")
    return out


def git_head(repo_root):
    try:
        r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_root,
                           capture_output=True, text=True, timeout=10)
        if r.returncode == 0:
            return r.stdout.strip()
    except Exception:
        pass
    return "(not a git repo / unavailable)"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest-dir", required=True)
    ap.add_argument("--task", required=True, help="path to task.md")
    ap.add_argument("--out", required=True)
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--max-tokens", type=int, default=150000)
    ap.add_argument("--gap", type=int, default=5,
                    help="merge ranges separated by <= this many lines")
    args = ap.parse_args()

    files, notes, questions, explorers, warnings = load_manifests(args.manifest_dir)

    try:
        with open(args.task, "r", encoding="utf-8") as f:
            task_text = f.read().strip()
    except OSError:
        task_text = "(task.md missing — orchestrator should have written it)"
        warnings.append(f"Task file {args.task} could not be read.")

    # ---- Build body sections (each is a list of lines) --------------------
    sections = []  # (toc_title, [lines])

    def add_section(title, lines):
        sections.append((title, lines))

    # Notes / constraints
    if notes:
        add_section("Repo facts & constraints",
                    ["## Repo facts & constraints", ""] +
                    [f"- {n}" for n in notes] + [""])
    if questions:
        add_section("Open questions",
                    ["## Open questions (unresolved by explorers)", ""] +
                    [f"- {q}" for q in questions] + [""])

    mention_entries = []
    file_stats = []
    for path in sorted(files):
        rec = files[path]
        if rec["mention"] and not rec["whole"] and not rec["ranges"]:
            note = "; ".join(rec["notes"]) or "(no note)"
            mention_entries.append(f"- `{path}` — {note}")
            continue
        lines = read_file_lines(args.repo_root, path, warnings)
        if lines is None:
            continue
        total = len(lines)
        if rec["whole"]:
            ranges = [(1, total)]
        else:
            ranges = merge_ranges(
                [(s, min(e, total)) for s, e in rec["ranges"] if s <= total],
                args.gap)
            if not ranges:
                warnings.append(f"{path}: all ranges beyond EOF ({total} lines)")
                continue
        body = [f"## FILE: {path}  ({total} lines on disk)"]
        for n in rec["notes"]:
            body.append(f"> {n}")
        body.append("")
        covered = 0
        for s, e in ranges:
            covered += e - s + 1
            body.append(f"### {path}:{s}-{e}")
            body.extend(render_code_block(lines, s, e, path))
            body.append("")
        add_section(f"FILE: {path}", body)
        file_stats.append((path, covered, total))

    if mention_entries:
        add_section("Mentioned files (not included in full)",
                    ["## Mentioned files (referenced but not included)", ""] +
                    mention_entries + [""])

    if warnings:
        add_section("Compiler warnings",
                    ["## Compiler warnings", ""] +
                    [f"- {w}" for w in warnings] + [""])

    # ---- Header + TOC (two-pass line offsets) -----------------------------
    header = [
        "# BRIEFING DOCUMENT",
        "",
        f"- Generated: {time.strftime('%Y-%m-%d %H:%M:%S %Z')}",
        f"- Git HEAD: {git_head(args.repo_root)}",
        f"- Explorers: {', '.join(explorers)}",
        "- Code sections below were copied verbatim from disk by",
        "  compile_briefing.py. Line numbers in the left gutter are the",
        "  ORIGINAL file line numbers (format: `   N<TAB>code`). Strip the",
        "  gutter when reproducing code.",
        "",
        "## TASK",
        "",
    ] + task_text.splitlines() + [""]

    toc_header = ["## TABLE OF CONTENTS (briefing line offsets)", ""]
    toc_lines_count = len(toc_header) + len(sections) + 1  # +1 trailing blank
    toc = list(toc_header)
    stats_placeholder_lines = 3
    # Layout: header + stats(3) + toc block + blank line, then sections.
    # 1-based line number of the first section:
    offset = len(header) + stats_placeholder_lines + toc_lines_count + 1 + 1
    for title, lines in sections:
        toc.append(f"- line {offset}: {title}")
        offset += len(lines)
    toc.append("")

    total_body_lines = sum(len(l) for _, l in sections)
    total_lines = len(header) + stats_placeholder_lines + len(toc) + 1 + total_body_lines

    doc_lines = list(header)
    # stats block (3 lines, matches stats_placeholder_lines)
    est_tokens_placeholder = "{EST_TOKENS}"
    doc_lines += [
        f"- Briefing size: {total_lines} lines, ~{est_tokens_placeholder} tokens,"
        f" {math.ceil(total_lines / CHUNK_LINES)} read-chunks of {CHUNK_LINES} lines",
        f"- Files included in full/partial: {len(file_stats)};"
        f" mentioned only: {len(mention_entries)}",
        "",
    ]
    doc_lines += toc + [""]
    for _, lines in sections:
        doc_lines += lines

    text = "\n".join(doc_lines) + "\n"
    est_tokens = int(len(text.encode("utf-8")) * TOKENS_PER_BYTE)
    text = text.replace(est_tokens_placeholder, str(est_tokens), 1)

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(text)

    # ---- Report ------------------------------------------------------------
    print(f"Briefing written: {args.out}")
    print(f"  lines:       {total_lines}")
    print(f"  est. tokens: {est_tokens}")
    print(f"  read chunks: {math.ceil(total_lines / CHUNK_LINES)} x {CHUNK_LINES} lines")
    print(f"  files:       {len(file_stats)} included, {len(mention_entries)} mention-only")
    for path, covered, total in sorted(file_stats, key=lambda t: -t[1])[:15]:
        print(f"    {covered:>6}/{total:<6} lines  {path}")
    if warnings:
        print(f"  WARNINGS ({len(warnings)}):")
        for w in warnings:
            print(f"    - {w}")
    if est_tokens > args.max_tokens:
        print(f"  OVER BUDGET: ~{est_tokens} tokens > {args.max_tokens}."
              f" Consider demoting large low-value files to mention_only"
              f" or narrowing ranges, then re-run.")


if __name__ == "__main__":
    main()
