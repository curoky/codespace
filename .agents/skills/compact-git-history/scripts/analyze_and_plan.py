#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "pydantic>=2.9",
#   "pyyaml>=6.0",
# ]
# ///
"""Read-only Git history analyzer and low-impact compaction plan generator.

Enforces `preflight_check()` fail-fast before analyzing:
  non-shallow, zero merges, single root, no tags, no submodules, no LFS,
  no GPG-signed commits, monotonic committer timestamps.

Produces:
  1. dead-and-temp-paths.txt  Phase A strip list for `git filter-repo --invert-paths`
                              (strictly excluding HEAD and -M rename Live Lineage).
  2. compact-plan.yaml        Phase B Pydantic v1.0 review plan using pull-to-merge
                              reordering (only pulls a later commit backward into an
                              earlier compatible group when all intervening commits are
                              path-disjoint; never swaps unrelated commits).

Never modifies the Git repository. Run via `uv run scripts/analyze_and_plan.py`.
"""

from __future__ import annotations

import argparse
import collections
import datetime
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from contracts import (
    GIT_BIN,
    ActionType,
    CommitRef,
    CompactPlan,
    LargeBlobStat,
    PlanGroup,
    PlanParameters,
    PlanSummary,
    StripPathStat,
    dump_model,
    is_temp_or_test_path,
    is_test_path,
    paths_conflict,
    preflight_check,
    write_strip_paths,
)

CONVENTIONAL_RE = re.compile(
    r"^(?P<type>[a-zA-Z]+)(?:\((?P<scope>[^)]+)\))?(?P<bang>!)?:\s*(?P<desc>.+)$"
)


def git_bytes(*args: str, cwd: str) -> bytes:
    return subprocess.check_output([GIT_BIN, *args], cwd=cwd)  # noqa: S603


def parse_head_tree(ref: str, cwd: str) -> tuple[set[str], set[str]]:
    """Return (head_paths, head_blob_shas) from `git ls-tree -r -z`."""
    raw = git_bytes("ls-tree", "-r", "-z", ref, cwd=cwd)
    paths: set[str] = set()
    blob_shas: set[str] = set()
    for entry in raw.split(b"\0"):
        if not entry or b"\t" not in entry:
            continue
        meta_b, path_b = entry.split(b"\t", 1)
        parts = meta_b.decode("utf-8", errors="replace").split(" ")
        if len(parts) >= 3 and parts[1] == "blob":
            blob_shas.add(parts[2])
        paths.add(path_b.decode("utf-8", errors="replace"))
    return paths, blob_shas


def parse_large_blobs(
    ref: str, min_bytes: int, head_blob_shas: set[str], cwd: str
) -> list[LargeBlobStat]:
    p1 = subprocess.Popen(  # noqa: S603
        [GIT_BIN, "rev-list", "--objects", ref], cwd=cwd, stdout=subprocess.PIPE
    )
    p2 = subprocess.Popen(  # noqa: S603
        [GIT_BIN, "cat-file", "--batch-check=%(objecttype) %(objectname) %(objectsize) %(rest)"],
        cwd=cwd,
        stdin=p1.stdout,
        stdout=subprocess.PIPE,
    )
    if p1.stdout is None or p2.stdout is None:
        raise RuntimeError("Failed to open git pipe for large blob scan.")
    p1.stdout.close()
    blobs: list[LargeBlobStat] = []
    for raw_line in p2.stdout:
        parts = raw_line.decode("utf-8", errors="replace").rstrip("\n").split(" ", 3)
        if len(parts) >= 3 and parts[0] == "blob":
            size = int(parts[2])
            path = parts[3] if len(parts) > 3 else ""
            if size >= min_bytes:
                blobs.append(
                    LargeBlobStat(
                        blob=parts[1],
                        size_bytes=size,
                        size_mib=round(size / (1024 * 1024), 2),
                        path=path,
                        in_head=parts[1] in head_blob_shas,
                    )
                )
    p2.wait()
    p1.wait()
    blobs.sort(key=lambda b: b.size_bytes, reverse=True)
    return blobs


def parse_commits(ref: str, cwd: str, rename_threshold: str) -> list[dict]:
    """Parse strictly linear commit history newest -> oldest with unlimited rename detection."""
    sep, fsep = "\x1e", "\x1f"
    fmt = f"{sep}%H{fsep}%T{fsep}%ct{fsep}%cd{fsep}%an{fsep}%ae{fsep}%s{fsep}%B{sep}"
    raw = git_bytes(
        "-c",
        "diff.renameLimit=0",
        "log",
        f"-M{rename_threshold}",
        "-z",
        "--date=short",
        f"--format={fmt}",
        "--name-status",
        ref,
        cwd=cwd,
    )
    commits: list[dict] = []
    chunks = raw.split(sep.encode("utf-8"))
    for idx in range(1, len(chunks), 2):
        fields = chunks[idx].decode("utf-8", errors="replace").split(fsep)
        if len(fields) < 8:
            continue
        files_raw = chunks[idx + 1] if idx + 1 < len(chunks) else b""
        chash, tree, ts_s, date_s, an, ae, subject, body = fields[:8]
        tokens = [
            t.decode("utf-8", errors="replace") for t in files_raw.lstrip(b"\n\0").split(b"\0") if t
        ]
        entries: list[tuple[str, ...]] = []
        i = 0
        while i < len(tokens):
            st = tokens[i]
            if st.startswith(("R", "C")) and i + 2 < len(tokens):
                entries.append((st, tokens[i + 1], tokens[i + 2]))
                i += 3
            elif i + 1 < len(tokens):
                entries.append((st, tokens[i + 1]))
                i += 2
            else:
                i += 1
        paths = {p for e in entries for p in e[1:]}
        statuses = {e[0][0] for e in entries}
        m = CONVENTIONAL_RE.match(subject.strip())
        commits.append(
            {
                "hash": chash,
                "short": chash[:8],
                "tree": tree,
                "timestamp": int(ts_s),
                "date": date_s,
                "author": f"{an} <{ae}>",
                "subject": subject,
                "body": body.strip(),
                "entries": entries,
                "paths": paths,
                "statuses": statuses,
                "has_rename_or_copy": bool(statuses & {"R", "C"}),
                "type": m.group("type").lower() if m else "",
                "scope": m.group("scope") if m and m.group("scope") else "",
                "breaking": bool((m and m.group("bang")) or "BREAKING CHANGE" in body),
            }
        )
    return commits


def compute_live_lineage(commits_rev: list[dict], head_files: set[str]) -> set[str]:
    live = set(head_files)
    for c in commits_rev:
        for e in c["entries"]:
            if e[0].startswith("R") and len(e) == 3 and e[2] in live:
                live.add(e[1])
    return live


def top_dirs(paths: set[str]) -> set[str]:
    return {p.split("/", 1)[0] if "/" in p else "<root>" for p in paths}


def overlap_ratio(a: set[str], b: set[str]) -> float:
    """Jaccard similarity (|A & B| / |A | B|) to prevent 1-file commits swallowing large commits."""
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _same_module(anchor: dict, cur: dict) -> bool:
    if top_dirs(anchor["paths"]) != top_dirs(cur["paths"]):
        return False
    return not (anchor["scope"] and cur["scope"] and anchor["scope"] != cur["scope"])


def can_squash(
    anchor: dict, prev: dict, cur: dict, min_overlap: float, max_gap_sec: int
) -> str | None:
    if anchor["breaking"] or cur["breaking"] or not anchor["paths"] or not cur["paths"]:
        return None
    if abs(cur["timestamp"] - prev["timestamp"]) > max_gap_sec:
        return None
    if abs(cur["timestamp"] - anchor["timestamp"]) > max_gap_sec * 2:
        return None
    if (
        overlap_ratio(anchor["paths"], cur["paths"]) >= min_overlap
        and overlap_ratio(prev["paths"], cur["paths"]) >= min_overlap
    ):
        return "file-overlap"
    if anchor["statuses"] == {"A"} and cur["statuses"] == {"A"} and _same_module(anchor, cur):
        return "consecutive-add"
    if anchor["statuses"] == {"D"} and cur["statuses"] == {"D"} and _same_module(anchor, cur):
        return "consecutive-delete"
    if (
        anchor["scope"]
        and anchor["scope"] == cur["scope"]
        and anchor["type"] == cur["type"]
        and top_dirs(anchor["paths"]) == top_dirs(cur["paths"])
    ):
        return "same-scope-window"
    return None


def synthesize_message(commits: list[dict]) -> str:
    if len(commits) == 1:
        return commits[0]["body"] or commits[0]["subject"]
    lead = commits[0]
    header = lead["subject"] if lead["type"] else f"chore: combine {len(commits)} related commits"
    bullets = "\n".join(f"- {c['subject']}" for c in commits)
    primary_author = commits[0]["author"]
    co_authors = sorted({c["author"] for c in commits if c["author"] != primary_author})
    trailers = (
        ("\n\n" + "\n".join(f"Co-authored-by: {a}" for a in co_authors)) if co_authors else ""
    )
    return f"{header}\n\n{bullets}{trailers}"


def to_ref(c: dict) -> CommitRef:
    return CommitRef(
        hash=c["hash"],
        short=c["short"],
        date=c["date"],
        timestamp=c["timestamp"],
        author=c["author"],
        subject=c["subject"],
        orig_idx=c["orig_idx"],
    )


def build_groups(
    commits_fwd: list[dict],
    window_size: int,
    max_gap_hours: float,
    min_overlap: float,
) -> list[PlanGroup]:
    """Phase B grouping with pull-to-merge reordering.

    Given `a, b, c, d, e`, `c` is pulled backward into `a` (yielding `[a+c], b, d, e`)
    ONLY when `c` can actually squash into `a` and has zero path conflict with every
    intervening group (`b`). Unmerged commits strictly keep their original order.
    """
    max_gap_sec = int(max_gap_hours * 3600)
    for i, c in enumerate(commits_fwd):
        c["orig_idx"] = i

    # 1. Identify empty commits first so they never masquerade as net-zero or block revert loops
    empty_indices = {idx for idx, c in enumerate(commits_fwd) if not c["paths"]}
    non_empty = [c for idx, c in enumerate(commits_fwd) if idx not in empty_indices]

    # 2. Identify non-overlapping short-window net-zero closed loops (back >= 2)
    net_zero_ranges: list[list[dict]] = []
    net_zero_orig: set[int] = set()
    for i, c in enumerate(non_empty):
        for back in range(2, min(6, i + 1)):
            start = i - back + 1
            if any(non_empty[k]["orig_idx"] in net_zero_orig for k in range(start - 1, i + 1)):
                continue
            if non_empty[i - back]["tree"] == c["tree"] and not any(
                non_empty[k]["breaking"] for k in range(start, i + 1)
            ):
                rng_commits = non_empty[start : i + 1]
                net_zero_orig.update(x["orig_idx"] for x in rng_commits)
                net_zero_ranges.append(rng_commits)
                break

    active = [c for c in non_empty if c["orig_idx"] not in net_zero_orig]

    # 3. Pull-to-merge: keep original order; pull `c` into an earlier same-day group if safe
    # Slot: {"commits", "files", "reasons", "reordered", "barrier"}
    slots: list[dict] = []
    for c in active:
        is_barrier = c["breaking"] or c["has_rename_or_copy"]
        merged = False
        if not is_barrier and window_size >= 1:
            for j in range(len(slots) - 1, -1, -1):
                slot = slots[j]
                anchor = slot["commits"][0]
                last = slot["commits"][-1]
                # Stop at calendar-day boundary, window limit, or barrier commit
                if slot["barrier"] or anchor["date"] != c["date"]:
                    break
                if c["orig_idx"] - anchor["orig_idx"] > window_size:
                    break
                reason = can_squash(anchor, last, c, min_overlap, max_gap_sec)
                if reason is not None:
                    slot["commits"].append(c)
                    slot["files"].update(c["paths"])
                    slot["reasons"].add(reason)
                    if j < len(slots) - 1:
                        slot["reordered"] = True
                    merged = True
                    break
                # Cannot pull `c` past an intervening group that touches conflicting paths
                if paths_conflict(c["paths"], slot["files"]):
                    break
        if not merged:
            slots.append(
                {
                    "commits": [c],
                    "files": set(c["paths"]),
                    "reasons": set(),
                    "reordered": False,
                    "barrier": is_barrier,
                }
            )

    raw_groups: list[tuple[ActionType, str, bool, bool, list[dict], list[str], str]] = []
    for slot in slots:
        clist = slot["commits"]
        files = sorted(slot["files"])
        types = {c["type"] for c in clist if c["type"]}
        authors = {c["author"] for c in clist}
        action: ActionType = "squash" if len(clist) > 1 else "keep"
        needs_review = action == "squash" and (
            len(types) > 1
            or len(authors) > 1
            or len(files) > 10
            or len(clist) > 5
            or any(c["breaking"] for c in clist)
        )
        raw_groups.append(
            (
                action,
                ",".join(sorted(slot["reasons"])) or "single",
                needs_review,
                slot["reordered"],
                clist,
                files,
                synthesize_message(clist),
            )
        )

    for rng_commits in net_zero_ranges:
        raw_groups.append(
            (
                "drop",
                "net-zero",
                True,
                False,
                rng_commits,
                sorted({p for c in rng_commits for p in c["paths"]}),
                synthesize_message(rng_commits),
            )
        )
    for idx in sorted(empty_indices):
        c = commits_fwd[idx]
        raw_groups.append(("drop", "empty", False, False, [c], [], c["subject"]))

    return [
        PlanGroup(
            index=idx,
            action=action,
            reason=reason,
            needs_review=needs_review,
            reordered=reordered_flag,
            commits=[to_ref(c) for c in clist],
            files=files,
            message=msg,
        )
        for idx, (action, reason, needs_review, reordered_flag, clist, files, msg) in enumerate(
            raw_groups, 1
        )
    ]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Preflight-check, analyze linear Git history, and emit contract v1.0 plan."
    )
    parser.add_argument("--repo", default=".", help="Path to Git repository (default: .)")
    parser.add_argument("--ref", default="HEAD", help="Git ref to analyze (default: HEAD)")
    parser.add_argument(
        "--rename-threshold", default="50%", help="Git -M threshold (default: 50%%)"
    )
    parser.add_argument(
        "--window",
        type=int,
        default=15,
        help="Same-day pull-to-merge lookback window (default: 15)",
    )
    parser.add_argument(
        "--max-gap-hours",
        type=float,
        default=24.0,
        help="Max hours between merged commits (default: 24)",
    )
    parser.add_argument(
        "--overlap",
        type=float,
        default=0.5,
        help="Min file overlap ratio for squash (default: 0.5)",
    )
    parser.add_argument(
        "--min-dead-edits",
        type=int,
        default=0,
        help=(
            "Opt-in: also strip any dead path edited >= N times "
            "(default: 0 = disabled to avoid hollow commits)"
        ),
    )
    parser.add_argument(
        "--large-blob-mb",
        type=float,
        default=1.0,
        help="Large blob threshold in MiB (default: 1.0)",
    )
    parser.add_argument(
        "--plan-out",
        default="/tmp/compact-plan.yaml",  # noqa: S108
        help="Output plan path (.yaml or .json)",
    )
    parser.add_argument(
        "--paths-out",
        default="/tmp/dead-and-temp-paths.txt",  # noqa: S108
        help="Output Phase A strip-paths list",
    )
    args = parser.parse_args()

    repo = str(Path(args.repo).resolve())
    violations = preflight_check(repo, args.ref)
    if violations:
        print("PREFLIGHT CHECK FAILED (refusing to continue):", file=sys.stderr)
        for v in violations:
            print(f"  - {v}", file=sys.stderr)
        return 2

    head_files, head_blob_shas = parse_head_tree(args.ref, cwd=repo)
    commits_rev = parse_commits(args.ref, cwd=repo, rename_threshold=args.rename_threshold)
    commits_fwd = list(reversed(commits_rev))
    live_lineage = compute_live_lineage(commits_rev, head_files)

    path_counts = collections.Counter(p for c in commits_fwd for p in c["paths"])
    truly_dead = set(path_counts) - live_lineage
    large_blobs = parse_large_blobs(
        args.ref, int(args.large_blob_mb * 1024 * 1024), head_blob_shas, cwd=repo
    )
    large_dead_paths = {b.path for b in large_blobs if not b.in_head and b.path in truly_dead}

    strip_candidates = (
        {
            p
            for p in truly_dead
            if is_temp_or_test_path(p)
            or p in large_dead_paths
            or (args.min_dead_edits > 0 and path_counts[p] >= args.min_dead_edits)
        }
        - live_lineage
        - head_files
    )

    clean_strip_paths = write_strip_paths(
        strip_candidates, protected=live_lineage | head_files, out_path=args.paths_out
    )
    active_tests = [p for p in head_files if is_test_path(p)]
    groups = build_groups(commits_fwd, args.window, args.max_gap_hours, args.overlap)

    plan = CompactPlan(
        reviewed=False,
        generated_at=datetime.datetime.now(datetime.UTC).isoformat(),
        repo=repo,
        source_ref=args.ref,
        source_head=commits_rev[0]["hash"] if commits_rev else "",
        parameters=PlanParameters(
            rename_threshold=args.rename_threshold,
            window=args.window,
            max_gap_hours=args.max_gap_hours,
            overlap=args.overlap,
            min_dead_edits=args.min_dead_edits,
            large_blob_mb=args.large_blob_mb,
        ),
        summary=PlanSummary(
            original_commits=len(commits_fwd),
            planned_commits=sum(1 for g in groups if g.action in ("keep", "squash")),
            squash_groups=sum(1 for g in groups if g.action == "squash"),
            dropped_commits=sum(len(g.commits) for g in groups if g.action == "drop"),
            needs_review_groups=sum(1 for g in groups if g.needs_review),
            head_files=len(head_files),
            live_lineage_paths=len(live_lineage),
            truly_dead_paths=len(truly_dead),
            strip_paths_count=len(clean_strip_paths),
            active_test_files_protected=len(active_tests),
            large_blobs_over_threshold=len(large_blobs),
            large_dead_blobs_over_threshold=sum(
                1 for b in large_blobs if not b.in_head and b.path in truly_dead
            ),
        ),
        top_strip_paths=[
            StripPathStat(path=p, commits=path_counts[p])
            for p in sorted(clean_strip_paths, key=lambda x: (-path_counts[x], x))[:30]
        ],
        top_large_blobs=large_blobs[:20],
        groups=groups,
    )
    dump_model(plan, args.plan_out)

    s = plan.summary
    print(f"Preflight PASSED:   {repo} ({args.ref}, linear single-root)")
    print(f"Original commits:   {s.original_commits}")
    print(
        f"Planned commits:    {s.planned_commits} "
        f"(squash groups: {s.squash_groups}, dropped commits: {s.dropped_commits})"
    )
    print(f"Needs review:       {s.needs_review_groups} group(s)")
    print(
        f"Live lineage:       {s.live_lineage_paths} paths protected "
        f"(HEAD: {s.head_files}, active tests: {s.active_test_files_protected})"
    )
    mode_label = (
        f"narrow + edits>={args.min_dead_edits}"
        if args.min_dead_edits > 0
        else "narrow (large+temp/test only)"
    )
    print(
        f"Phase A strip list: {s.strip_paths_count} / {s.truly_dead_paths} "
        f"truly dead paths [{mode_label}] -> {args.paths_out}"
    )
    print(
        f"Large blobs (>={args.large_blob_mb:g}M): {s.large_blobs_over_threshold} total "
        f"({s.large_dead_blobs_over_threshold} dead)"
    )
    print(f"Phase B plan:       {args.plan_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
