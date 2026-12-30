#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "pydantic>=2.9",
#   "pyyaml>=6.0",
# ]
# ///
"""Validate and apply a reviewed compact-plan.yaml (schema v1.0) onto a new branch.

Enforces fail-fast checks before touching Git objects:
  1. `preflight_check()` (valid ref, non-shallow, linear single-root, no tags/submodules/LFS/GPG,
     monotonic committer timestamps).
  2. Pydantic v2 schema v1.0 validation + unique commit hashes & group indices.
  3. Review gate: `reviewed: true` and no unresolved `needs_review: true` groups.
  4. Partition completeness: union of commits matches `git rev-list <source_head>`.
  5. Drop safety: every contiguous dropped run is net-zero / empty (unless `--allow-tree-diff`).
  6. Anchor monotonicity & DAG commutation safety: active group anchors stay strictly
     chronological, and any commit pair inverted in order must touch disjoint paths.

Applies deltas via low-level Git plumbing (deletions before upserts to avoid D/F conflicts),
preserves the anchor (first) commit's author/committer and both dates verbatim, verifies
`source_head^{tree} == target_branch^{tree}`, zero date mismatches, and monotonic committer
timestamps, and emits `compact-verify.yaml`.

Never modifies the source branch. Run via `uv run scripts/apply_plan.py`.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parent))
from contracts import (
    GIT_BIN,
    CompactPlan,
    VerificationReport,
    dump_model,
    is_test_path,
    load_plan,
    paths_conflict,
    preflight_check,
)

ZERO_SHA = "0" * 40


def git(
    *args: str, cwd: str, env: dict[str, str] | None = None, input_bytes: bytes | None = None
) -> bytes:
    return subprocess.check_output(  # noqa: S603
        [GIT_BIN, *args], cwd=cwd, env=env, input=input_bytes
    )


def get_empty_tree(cwd: str) -> str:
    return git("hash-object", "-t", "tree", "/dev/null", cwd=cwd).decode().strip()


def get_head_files(ref: str, cwd: str) -> set[str]:
    raw = git("ls-tree", "-r", "-z", "--name-only", ref, cwd=cwd)
    return {p.decode("utf-8", errors="replace") for p in raw.split(b"\0") if p}


def get_commit_files(commit_hash: str, parent_ref: str, cwd: str) -> set[str]:
    raw = git(
        "diff-tree",
        "--raw",
        "-z",
        "-r",
        "--no-renames",
        "--no-commit-id",
        parent_ref,
        commit_hash,
        cwd=cwd,
    )
    tokens = raw.split(b"\0")
    return {
        tokens[i + 1].decode("utf-8", errors="replace")
        for i in range(0, len(tokens) - 1, 2)
        if tokens[i].startswith(b":")
    }


def get_commit_meta(commit_hash: str, cwd: str) -> dict[str, str]:
    sep = "\x1f"
    raw = git(
        "show",
        "-s",
        f"--format=%P{sep}%an{sep}%ae{sep}%ai{sep}%cn{sep}%ce{sep}%ci",
        commit_hash,
        cwd=cwd,
    )
    parent, an, ae, ad, cn, ce, cd = raw.decode("utf-8", errors="replace").rstrip("\n").split(sep)
    return {"parent": parent.strip(), "an": an, "ae": ae, "ad": ad, "cn": cn, "ce": ce, "cd": cd}


def verify_repo_invariants(
    plan: CompactPlan,
    repo: str,
    allow_unreviewed: bool,
    allow_tree_diff: bool = False,
) -> list[str]:
    errors: list[str] = []
    if not allow_unreviewed and not plan.reviewed:
        errors.append(
            "Plan is not marked `reviewed: true`. Complete review or pass --allow-unreviewed."
        )
    if not allow_unreviewed:
        unresolved = [g.index for g in plan.groups if g.needs_review]
        if unresolved:
            errors.append(f"Unresolved `needs_review: true` groups: {unresolved[:15]}")

    expected_hashes = git("rev-list", "--reverse", plan.source_head, cwd=repo).decode().splitlines()
    expected_order = {h: idx for idx, h in enumerate(expected_hashes)}
    plan_hashes = {c.hash for g in plan.groups for c in g.commits}

    missing = set(expected_hashes) - plan_hashes
    extra = plan_hashes - set(expected_hashes)
    if missing:
        errors.append(
            f"Partition error: {len(missing)} commit(s) missing (e.g. {next(iter(missing))[:8]})."
        )
    if extra:
        errors.append(
            f"Partition error: {len(extra)} unknown commit(s) (e.g. {next(iter(extra))[:8]})."
        )
    if errors:
        return errors

    empty_tree = get_empty_tree(repo)

    if not allow_tree_diff:
        dropped_indices = sorted(
            expected_order[c.hash] for g in plan.groups if g.action == "drop" for c in g.commits
        )
        if dropped_indices:
            runs: list[tuple[int, int]] = []
            run_start = run_end = dropped_indices[0]
            for idx in dropped_indices[1:]:
                if idx == run_end + 1:
                    run_end = idx
                else:
                    runs.append((run_start, run_end))
                    run_start = run_end = idx
            runs.append((run_start, run_end))

            for start, end in runs:
                base_tree = (
                    empty_tree
                    if start == 0
                    else git("rev-parse", f"{expected_hashes[start - 1]}^{{tree}}", cwd=repo)
                    .decode()
                    .strip()
                )
                end_tree = (
                    git("rev-parse", f"{expected_hashes[end]}^{{tree}}", cwd=repo).decode().strip()
                )
                if end_tree != base_tree:
                    span = f"#{start}" if start == end else f"#{start}..#{end}"
                    sample = ", ".join(
                        expected_hashes[k][:8] for k in range(start, min(end + 1, start + 5))
                    )
                    errors.append(
                        f"Unsafe drop: commit(s) {sample} (orig {span}) change tree "
                        f"({base_tree[:8]} -> {end_tree[:8]}); only empty or net-zero drops "
                        "are allowed (pass --allow-tree-diff to override)."
                    )

    active_groups = [g for g in plan.groups if g.action in ("keep", "squash")]
    max_anchor_idx = -1
    max_group_index = -1
    for g in active_groups:
        anchor_idx = expected_order[g.commits[0].hash]
        if anchor_idx < max_anchor_idx:
            errors.append(
                f"Non-monotonic group anchor order: group #{g.index} "
                f"({g.commits[0].short}, orig #{anchor_idx}) appears after group "
                f"#{max_group_index} (orig #{max_anchor_idx}). "
                "When splitting a reordered [PULL] group, restore split commits to their "
                "original chronological slot."
            )
            if len(errors) >= 10:
                return errors
        else:
            max_anchor_idx = anchor_idx
            max_group_index = g.index

    active_order = [(expected_order[c.hash], c.hash) for g in active_groups for c in g.commits]
    files_cache: dict[str, set[str]] = {}

    def files_of(h: str) -> set[str]:
        if h not in files_cache:
            meta = get_commit_meta(h, cwd=repo)
            files_cache[h] = get_commit_files(h, meta["parent"] or empty_tree, cwd=repo)
        return files_cache[h]

    seen_before: list[tuple[int, str]] = []
    max_orig = -1
    for orig_idx, h in active_order:
        if orig_idx < max_orig:
            for prev_orig, prev_h in seen_before:
                if prev_orig > orig_idx and paths_conflict(files_of(h), files_of(prev_h)):
                    errors.append(
                        f"Illegal reorder: {prev_h[:8]} (orig #{prev_orig}) placed before "
                        f"{h[:8]} (orig #{orig_idx}) despite conflicting paths."
                    )
                    if len(errors) >= 10:
                        return errors
        else:
            max_orig = orig_idx
        seen_before.append((orig_idx, h))
    return errors


def collect_message_warnings(plan: CompactPlan) -> list[str]:
    """Collect non-blocking review warnings for squash/rewrite commit subjects."""
    warnings: list[str] = []
    for g in plan.groups:
        if g.action not in ("keep", "squash"):
            continue
        subject = g.message.splitlines()[0].strip() if g.message.strip() else ""
        if g.action == "squash" and subject == g.commits[0].subject.strip():
            warnings.append(
                f"Group #{g.index} (squash, {len(g.commits)} commits): subject still matches "
                f"anchor verbatim ({subject[:60]!r}); verify it covers net changes of all commits."
            )
        if len(subject) > 72 and subject != g.commits[0].subject.strip():
            warnings.append(
                f"Group #{g.index}: rewritten subject is {len(subject)} chars (> 72); "
                "shorten subject and move file/version details into body."
            )
    return warnings


def apply_commit_delta_to_index(
    commit_hash: str, parent_ref: str, cwd: str, index_env: dict[str, str]
) -> None:
    raw = git(
        "diff-tree",
        "--raw",
        "-z",
        "-r",
        "--no-renames",
        "--no-commit-id",
        parent_ref,
        commit_hash,
        cwd=cwd,
    )
    if not raw:
        return
    tokens = raw.split(b"\0")
    deletes: list[bytes] = []
    upserts: list[bytes] = []
    for i in range(0, len(tokens) - 1, 2):
        meta = tokens[i].decode("utf-8", errors="replace")
        if not meta.startswith(":"):
            continue
        parts = meta[1:].split(" ")
        if len(parts) < 5:
            continue
        dst_mode, dst_sha, status = parts[1], parts[3], parts[4]
        path_bytes = tokens[i + 1]
        if status == "D" or dst_mode == "000000":
            deletes.append(f"0 {ZERO_SHA}\t".encode() + path_bytes + b"\0")
        else:
            upserts.append(f"{dst_mode} {dst_sha}\t".encode() + path_bytes + b"\0")
    ordered = deletes + upserts
    if ordered:
        git(
            "update-index",
            "-z",
            "--index-info",
            cwd=cwd,
            env=index_env,
            input_bytes=b"".join(ordered),
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Preflight-check, validate, and apply compact-plan.yaml (v1.0)."
    )
    parser.add_argument("--repo", default=".", help="Path to Git repository (default: .)")
    parser.add_argument(
        "--plan",
        default="/tmp/compact-plan.yaml",  # noqa: S108
        help="Reviewed plan path (.yaml or .json)",
    )
    parser.add_argument(
        "--branch", default="rewritten", help="Target new branch name (default: rewritten)"
    )
    parser.add_argument(
        "--report-out",
        default="/tmp/compact-verify.yaml",  # noqa: S108
        help="Verification report output path",
    )
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="Run preflight and plan contract validation only",
    )
    parser.add_argument(
        "--allow-unreviewed",
        action="store_true",
        help="Bypass `reviewed: true` and `needs_review` gate",
    )
    parser.add_argument(
        "--skip-empty",
        action="store_true",
        help="Skip emitting a commit if squash yields identical tree to parent",
    )
    parser.add_argument(
        "--force-branch", action="store_true", help="Overwrite target branch if it already exists"
    )
    parser.add_argument(
        "--allow-tree-diff",
        action="store_true",
        help="Do not fail if final tree differs from source_head",
    )
    args = parser.parse_args()

    repo = str(Path(args.repo).resolve())
    try:
        plan = load_plan(args.plan)
    except (OSError, json.JSONDecodeError, yaml.YAMLError, ValidationError) as exc:
        print(f"PLAN LOAD / SCHEMA VALIDATION FAILED:\n{exc}", file=sys.stderr)
        return 2

    violations = preflight_check(repo, plan.source_head)
    if violations:
        print("PREFLIGHT CHECK FAILED (refusing to continue):", file=sys.stderr)
        for v in violations:
            print(f"  - {v}", file=sys.stderr)
        return 2

    errors = verify_repo_invariants(
        plan,
        repo=repo,
        allow_unreviewed=args.allow_unreviewed,
        allow_tree_diff=args.allow_tree_diff,
    )
    if errors:
        print("CONTRACT VALIDATION FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 2

    msg_warnings = collect_message_warnings(plan)
    print(
        "PREFLIGHT & CONTRACT VALIDATION PASSED "
        "(v1.0, linear history, partition complete, anchor order, drops & DAG commutation valid)."
    )
    if args.validate_only:
        if msg_warnings:
            print(f"REVIEW WARNINGS ({len(msg_warnings)}):", file=sys.stderr)
            for w in msg_warnings[:20]:
                print(f"  WARN: {w}", file=sys.stderr)
            if len(msg_warnings) > 20:
                print(f"  ... and {len(msg_warnings) - 20} more warning(s).", file=sys.stderr)
        return 0

    sym = subprocess.run(  # noqa: S603
        [GIT_BIN, "symbolic-ref", "--short", "-q", "HEAD"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    current_branch = sym.stdout.strip() if sym.returncode == 0 else ""
    if current_branch and args.branch == current_branch:
        print(f"ERROR: Target branch '{args.branch}' is currently checked out.", file=sys.stderr)
        return 2

    exists = (
        subprocess.run(  # noqa: S603
            [GIT_BIN, "show-ref", "--verify", "--quiet", f"refs/heads/{args.branch}"], cwd=repo
        ).returncode
        == 0
    )
    if exists and not args.force_branch:
        print(
            f"ERROR: Branch '{args.branch}' already exists. Pass --force-branch to overwrite.",
            file=sys.stderr,
        )
        return 2

    empty_tree = get_empty_tree(repo)
    active_groups = [g for g in plan.groups if g.action in ("keep", "squash")]
    if not active_groups:
        print(
            "ERROR: Plan has zero keep/squash groups; refusing to create an empty branch.",
            file=sys.stderr,
        )
        return 2

    base_env = os.environ.copy()
    new_parent: str | None = None
    prev_tree_sha: str = empty_tree
    created = 0
    empty_created = 0
    warnings: list[str] = list(msg_warnings)
    emitted_anchors: list[tuple[str, dict[str, str]]] = []

    with tempfile.TemporaryDirectory(prefix="git-compact-idx-") as tmp_dir:
        index_env = {**base_env, "GIT_INDEX_FILE": str(Path(tmp_dir) / "index")}
        git("read-tree", "--empty", cwd=repo, env=index_env)
        for g in active_groups:
            for c in g.commits:
                meta = get_commit_meta(c.hash, cwd=repo)
                apply_commit_delta_to_index(
                    c.hash, meta["parent"] or empty_tree, cwd=repo, index_env=index_env
                )
            tree_sha = git("write-tree", cwd=repo, env=index_env).decode().strip()
            if tree_sha == prev_tree_sha:
                if args.skip_empty:
                    warnings.append(f"Skipped group #{g.index} (tree unchanged after squash).")
                    continue
                empty_created += 1
                warnings.append(
                    f"Group #{g.index} produced an empty commit; consider dropping or --skip-empty."
                )

            # Preserve anchor (first) commit's author/committer and both dates verbatim
            anchor_meta = get_commit_meta(g.commits[0].hash, cwd=repo)
            commit_env = {
                **base_env,
                "GIT_AUTHOR_NAME": anchor_meta["an"],
                "GIT_AUTHOR_EMAIL": anchor_meta["ae"],
                "GIT_AUTHOR_DATE": anchor_meta["ad"],
                "GIT_COMMITTER_NAME": anchor_meta["cn"],
                "GIT_COMMITTER_EMAIL": anchor_meta["ce"],
                "GIT_COMMITTER_DATE": anchor_meta["cd"],
            }
            cmd = ["commit-tree", tree_sha] + (["-p", new_parent] if new_parent else [])
            new_parent = (
                git(
                    *cmd,
                    cwd=repo,
                    env=commit_env,
                    input_bytes=(g.message.rstrip("\n") + "\n").encode(),
                )
                .decode()
                .strip()
            )
            emitted_anchors.append((new_parent, anchor_meta))
            prev_tree_sha = tree_sha
            created += 1

    if new_parent is None:
        print(
            "ERROR: No commits were created (all active groups skipped as empty).", file=sys.stderr
        )
        return 2
    git("update-ref", f"refs/heads/{args.branch}", new_parent, cwd=repo)

    src_tree = git("rev-parse", f"{plan.source_head}^{{tree}}", cwd=repo).decode().strip()
    dst_tree = git("rev-parse", f"{args.branch}^{{tree}}", cwd=repo).decode().strip()
    tree_equal = src_tree == dst_tree
    diff_stat = (
        ""
        if tree_equal
        else git("diff", "--stat", plan.source_head, args.branch, cwd=repo)
        .decode("utf-8", errors="replace")
        .strip()
    )
    src_tests = {p for p in get_head_files(plan.source_head, cwd=repo) if is_test_path(p)}
    dst_tests = {p for p in get_head_files(args.branch, cwd=repo) if is_test_path(p)}
    tests_intact = src_tests == dst_tests
    original_count = len(git("rev-list", plan.source_head, cwd=repo).decode().splitlines())

    sep = "\x1f"
    log_fmt = sep.join(("%an", "%ae", "%ai", "%cn", "%ce", "%ci", "%ct"))
    dst_records = (
        git("log", "--reverse", f"--format={log_fmt}", args.branch, cwd=repo)
        .decode("utf-8", errors="replace")
        .splitlines()
    )
    date_mismatches = 0
    dst_ts: list[int] = []
    for rec, (_, expected_meta) in zip(dst_records, emitted_anchors, strict=True):
        an, ae, ad, cn, ce, cd, ct = rec.split(sep)
        if (an, ae, ad, cn, ce, cd) != (
            expected_meta["an"],
            expected_meta["ae"],
            expected_meta["ad"],
            expected_meta["cn"],
            expected_meta["ce"],
            expected_meta["cd"],
        ):
            date_mismatches += 1
        dst_ts.append(int(ct))
    non_monotonic = sum(1 for i in range(1, len(dst_ts)) if dst_ts[i] < dst_ts[i - 1])

    report = VerificationReport(
        verified_at=datetime.datetime.now(datetime.UTC).isoformat(),
        repo=repo,
        source_head=plan.source_head,
        target_branch=args.branch,
        target_head=new_parent,
        original_commits=original_count,
        rewritten_commits=created,
        empty_commits_created=empty_created,
        date_mismatches=date_mismatches,
        non_monotonic_committer_ts=non_monotonic,
        tree_diff_empty=tree_equal,
        tree_diff_stat=diff_stat,
        active_test_files_intact=tests_intact,
        active_test_files_count=len(dst_tests),
        warnings=warnings,
    )
    dump_model(report, args.report_out)

    print(
        f"Created branch '{args.branch}' at {new_parent[:8]} "
        f"({original_count} -> {created} commits, empty: {empty_created}, "
        f"date_mismatches: {date_mismatches}, non_monotonic_ts: {non_monotonic})."
    )
    print(f"Verification report: {args.report_out}")
    for w in warnings:
        print(f"  WARN: {w}", file=sys.stderr)
    if not tree_equal:
        print(
            f"WARNING: Tree hash mismatch ({src_tree[:8]} != {dst_tree[:8]}):\n{diff_stat}",
            file=sys.stderr,
        )
        if not args.allow_tree_diff:
            return 1
    else:
        print(
            f"VERIFIED: {plan.source_head[:8]}^{{tree}} == {args.branch}^{{tree}} "
            f"({dst_tree[:8]}, byte-for-byte identical)."
        )
    if not tests_intact and not args.allow_tree_diff:
        print("WARNING: Active test file set changed.", file=sys.stderr)
        return 1
    if date_mismatches > 0 or non_monotonic > 0:
        print(
            f"ERROR: Timestamp invariant violated (date_mismatches={date_mismatches}, "
            f"non_monotonic_committer_ts={non_monotonic}).",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
