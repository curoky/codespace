"""Pydantic v2 artifact contracts (schema v1.0), preflight checks, and shared invariants.

Defines the three stage handoff artifacts:
  1. dead-and-temp-paths.txt  (normalized, sorted relative paths; disjoint from HEAD & Live Lineage)
  2. compact-plan.yaml        (CompactPlan v1.0: reviewable reorder/squash/drop plan + review gate)
  3. compact-verify.yaml      (VerificationReport v1.0: post-apply tree & test integrity report)
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION: Literal["1.0"] = "1.0"
ActionType = Literal["keep", "squash", "drop"]

# Dedicated test-file matcher (used for active test protection & verification)
TEST_PATH_RE = re.compile(
    r"(^|/)(tests?|__tests__|testdata|fixtures)(/|$)|"
    r"(_test\.|\.test\.|\.spec\.|test_[^/]+\.py$)",
    re.IGNORECASE,
)

# Temporary, generated, cache, and regression artifact matcher
TEMP_ARTIFACT_RE = re.compile(
    r"(^|/)(tmp|temp|regression|\.pytest_cache|__pycache__|\.mypy_cache|\.ruff_cache)(/|$)|"
    r"\.(log|tmp|bak|swp|DS_Store)$",
    re.IGNORECASE,
)


def is_test_path(path: str) -> bool:
    return bool(TEST_PATH_RE.search(path))


def is_temp_or_test_path(path: str) -> bool:
    return bool(TEST_PATH_RE.search(path) or TEMP_ARTIFACT_RE.search(path))


def paths_conflict(a: set[str], b: set[str]) -> bool:
    """Return True if two path sets overlap or have a directory/file prefix conflict."""
    if not a or not b:
        return False
    if a & b:
        return True
    return any(pb.startswith(pa + "/") or pa.startswith(pb + "/") for pa in a for pb in b)


GIT_BIN = shutil.which("git") or "git"


def _git_text(*args: str, cwd: str) -> str:
    return subprocess.check_output(  # noqa: S603
        [GIT_BIN, *args], cwd=cwd
    ).decode("utf-8", errors="replace")


def preflight_check(repo: str, ref: str = "HEAD") -> list[str]:
    """Fail-fast repository precondition checks. Returns a list of violation messages."""
    violations: list[str] = []

    verify = subprocess.run(  # noqa: S603
        [GIT_BIN, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    if verify.returncode != 0:
        return [
            f"Ref {ref!r} does not resolve to a commit in {repo} "
            "(if Phase A ran git-filter-repo, regenerate compact-plan.yaml on the filtered clone)."
        ]

    if _git_text("rev-parse", "--is-shallow-repository", cwd=repo).strip() == "true":
        violations.append(
            "Repository is a shallow clone (`--is-shallow-repository=true`). "
            "Unshallow before compacting."
        )

    merges = _git_text("rev-list", "--merges", ref, cwd=repo).splitlines()
    if merges:
        sample = ", ".join(m[:8] for m in merges[:5])
        violations.append(
            f"Found {len(merges)} merge commit(s) ({sample}). History must be strictly linear; "
            "linearize merges in the isolated clone first (e.g. `git rebase --root` or replay)."
        )

    roots = _git_text("rev-list", "--max-parents=0", ref, cwd=repo).splitlines()
    if len(roots) != 1:
        sample = ", ".join(r[:8] for r in roots[:5])
        violations.append(f"Expected exactly 1 root commit, found {len(roots)} ({sample}).")

    tags = _git_text("tag", "-l", cwd=repo).splitlines()
    if tags:
        violations.append(
            f"Found {len(tags)} tag(s) ({', '.join(tags[:5])}). "
            "Delete or archive tags in the isolated clone before rewriting."
        )

    tree_lines = _git_text("ls-tree", "-r", ref, cwd=repo).splitlines()
    submodules = [line.split("\t", 1)[1] for line in tree_lines if line.startswith("160000 ")]
    if submodules:
        violations.append(
            f"Found {len(submodules)} submodule(s) ({', '.join(submodules[:5])}). "
            "Submodules are not supported."
        )

    gitattrs = subprocess.run(  # noqa: S603
        [GIT_BIN, "show", f"{ref}:.gitattributes"], cwd=repo, capture_output=True, text=True
    )
    if gitattrs.returncode == 0 and "filter=lfs" in gitattrs.stdout:
        violations.append(
            "Found Git LFS (`filter=lfs` in `.gitattributes`). "
            "Git LFS repositories are not supported."
        )

    signed = [
        s for s in _git_text("log", "--format=%G?", ref, cwd=repo).splitlines() if s and s != "N"
    ]
    if signed:
        violations.append(
            f"Found {len(signed)} GPG-signed commit(s). Rewriting would invalidate signatures."
        )

    timestamps = [
        int(t)
        for t in _git_text("rev-list", "--reverse", "--format=%ct", ref, cwd=repo).splitlines()
        if t.isdigit()
    ]
    non_mono = sum(1 for i in range(1, len(timestamps)) if timestamps[i] < timestamps[i - 1])
    if non_mono:
        violations.append(
            f"Found {non_mono} non-monotonic committer timestamp(s). "
            "Normalize timestamps before compacting."
        )

    return violations


class _LiteralStr(str):
    """Marker for PyYAML to emit multi-line strings in readable block (`|`) style."""


class _PlanDumper(yaml.SafeDumper):
    pass


def _represent_literal_str(dumper: yaml.SafeDumper, data: _LiteralStr) -> yaml.ScalarNode:
    return dumper.represent_scalar("tag:yaml.org,2002:str", str(data), style="|")


_PlanDumper.add_representer(_LiteralStr, _represent_literal_str)


def _prepare_yaml(obj: object) -> object:
    if isinstance(obj, dict):
        return {k: _prepare_yaml(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_prepare_yaml(v) for v in obj]
    if isinstance(obj, str) and "\n" in obj:
        return _LiteralStr(obj)
    return obj


class CommitRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hash: str = Field(min_length=7, max_length=64)
    short: str = Field(min_length=7, max_length=12)
    date: str
    timestamp: int
    author: str
    subject: str
    orig_idx: int = Field(ge=0)


class PlanGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=1)
    action: ActionType
    reason: str = Field(min_length=1)
    needs_review: bool = False
    reordered: bool = False
    commits: list[CommitRef] = Field(min_length=1)
    files: list[str] = Field(default_factory=list)
    message: str

    @model_validator(mode="after")
    def _check_action_invariants(self) -> PlanGroup:
        if self.action in ("keep", "squash") and not self.message.strip():
            raise ValueError(
                f"Group #{self.index}: 'message' must be non-empty for action={self.action!r}."
            )
        if self.action == "keep" and len(self.commits) != 1:
            raise ValueError(f"Group #{self.index}: action='keep' must contain exactly 1 commit.")
        if self.action == "squash" and len(self.commits) < 2:
            raise ValueError(
                f"Group #{self.index}: action='squash' must contain at least 2 commits."
            )
        return self


class PlanParameters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rename_threshold: str
    window: int = Field(ge=1)
    max_gap_hours: float = Field(gt=0)
    overlap: float = Field(ge=0.0, le=1.0)
    min_dead_edits: int = Field(ge=0)
    large_blob_mb: float = Field(gt=0)


class PlanSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    original_commits: int = Field(ge=0)
    planned_commits: int = Field(ge=0)
    squash_groups: int = Field(ge=0)
    dropped_commits: int = Field(ge=0)
    needs_review_groups: int = Field(ge=0)
    head_files: int = Field(ge=0)
    live_lineage_paths: int = Field(ge=0)
    truly_dead_paths: int = Field(ge=0)
    strip_paths_count: int = Field(ge=0)
    active_test_files_protected: int = Field(ge=0)
    large_blobs_over_threshold: int = Field(ge=0)
    large_dead_blobs_over_threshold: int = Field(ge=0)


class StripPathStat(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    commits: int = Field(ge=1)


class LargeBlobStat(BaseModel):
    model_config = ConfigDict(extra="forbid")

    blob: str
    size_bytes: int = Field(ge=0)
    size_mib: float = Field(ge=0.0)
    path: str
    in_head: bool


class CompactPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = SCHEMA_VERSION
    reviewed: bool = False
    generated_at: str
    repo: str
    source_ref: str
    source_head: str = Field(min_length=7, max_length=64)
    parameters: PlanParameters
    summary: PlanSummary
    top_strip_paths: list[StripPathStat] = Field(default_factory=list)
    top_large_blobs: list[LargeBlobStat] = Field(default_factory=list)
    groups: list[PlanGroup] = Field(min_length=1)

    @field_validator("groups")
    @classmethod
    def _check_unique_commits_and_indices(cls, groups: list[PlanGroup]) -> list[PlanGroup]:
        seen_hashes: set[str] = set()
        seen_indices: set[int] = set()
        for g in groups:
            if g.index in seen_indices:
                raise ValueError(f"Duplicate group index #{g.index} in plan.")
            seen_indices.add(g.index)
            for c in g.commits:
                if c.hash in seen_hashes:
                    raise ValueError(f"Duplicate commit hash {c.short} across plan groups.")
                seen_hashes.add(c.hash)
        return groups


class VerificationReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = SCHEMA_VERSION
    verified_at: str
    repo: str
    source_head: str
    target_branch: str
    target_head: str
    original_commits: int = Field(ge=0)
    rewritten_commits: int = Field(ge=0)
    empty_commits_created: int = Field(default=0, ge=0)
    date_mismatches: int = Field(default=0, ge=0)
    non_monotonic_committer_ts: int = Field(default=0, ge=0)
    tree_diff_empty: bool
    tree_diff_stat: str
    active_test_files_intact: bool
    active_test_files_count: int = Field(ge=0)
    warnings: list[str] = Field(default_factory=list)


def write_strip_paths(paths: set[str], protected: set[str], out_path: str | Path) -> list[str]:
    """Validate and write Artifact 1 (`dead-and-temp-paths.txt`)."""
    bad_overlap = paths & protected
    if bad_overlap:
        raise ValueError(
            f"Strip paths intersect protected HEAD/Live-Lineage paths: {sorted(bad_overlap)[:5]}"
        )
    cleaned = sorted(
        p
        for p in paths
        if p and not p.startswith("/") and not p.endswith("/") and ".." not in Path(p).parts
    )
    Path(out_path).write_text("\n".join(cleaned) + ("\n" if cleaned else ""), encoding="utf-8")
    return cleaned


def dump_model(model: BaseModel, out_path: str | Path) -> None:
    """Serialize a Pydantic contract model to YAML (default) or JSON based on extension."""
    target = Path(out_path)
    data = model.model_dump(mode="json")
    if target.suffix.lower() == ".json":
        target.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    else:
        target.write_text(
            yaml.dump(
                _prepare_yaml(data),
                Dumper=_PlanDumper,
                sort_keys=False,
                allow_unicode=True,
                width=100,
            ),
            encoding="utf-8",
        )


def load_plan(plan_path: str | Path) -> CompactPlan:
    """Load and strictly validate Artifact 2 (`compact-plan.yaml` or `.json`)."""
    raw_text = Path(plan_path).read_text(encoding="utf-8")
    data = (
        json.loads(raw_text)
        if Path(plan_path).suffix.lower() == ".json"
        else yaml.safe_load(raw_text)
    )
    return CompactPlan.model_validate(data)
