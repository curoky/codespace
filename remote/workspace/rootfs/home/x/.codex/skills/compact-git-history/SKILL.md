---
name: compact-git-history
description: 仅在用户明确点名或明确要求精简/压缩既有 Git 提交历史时使用：以低影响、保可回溯性为前提整理线性仓库，前置校验无 merge/单一 root/无 tag/无 submodule/无 LFS/无 GPG 签名与时间单调，按契约拆分路径剥离（Phase A）与同日拉回合并（Phase B），保留原始作者与两类原始时间戳，并校验最终工作树哈希字节级一致。不用于日常 rebase/squash、修改单条 commit，也不做分代压缩、日期重排（改用 `retime-git-history`）或剥离仍在 HEAD 中的测试文件。
---

# Compact Git History

在尽量不损害 `git blame`、`git log --follow` 和功能演进可读性的前提下，采用**硬前置门禁 + 契约驱动 + 两段式人机分工**精简冗余 commit 与历史大对象。

## Preconditions（Fail-Fast 硬门禁）

`analyze_and_plan.py` 与 `apply_plan.py` 入口第一步都会执行 `preflight_check()`，**任一项不满足立即终止，不继续执行**：

- 非浅克隆（`--is-shallow-repository=false`）。
- **无 merge commit** 且 **单一 root commit**（严格线性历史；若原仓库存在少量 merge，先在隔离克隆内线性化后再执行本流程）。
- 无 tag、无 submodule（无 `160000` gitlink）、无 Git LFS（`.gitattributes` 不含 `filter=lfs`）、无 GPG 签名 commit。
- Committer 时间戳单调递增（无倒挂）。
- 不限制单一 committer/author；跨多作者合并时自动追加 `Co-authored-by:` trailer。

## Scope

- **只读优先**：未获用户明确执行授权前，只生成待审产物并汇报预期收益，不改写任何分支或远端引用。
- **职责严格解耦**：
  - **Phase A（`git-filter-repo`）**专职剥离彻底消亡文件、临时/回归大产物与已删旧测试；
  - **Phase B（`analyze_and_plan.py` → 人工/Agent 审阅 → `apply_plan.py`）**专职同日拉回合并（Pull-to-Merge）、相邻合并与 Net-Zero/空提交消除，不兼职路径删除。
- **可回溯性底线**：
  - 禁止**分代压缩**（如按季度/半年打包无关特性）或跨长周期无边界 squash；对 1.5 年前的裸时间戳自动提交及同主题 build/CI/linter 连续迭代，允许按**同一语义主题**适当放宽时间窗并重写 Conventional Commit message，但不得把无关功能混桶。
  - 必须通过 `-M50%` 追踪重命名血缘，保留所有现存文件的历史前身。
  - 仍在 `HEAD` 中的测试文件仅允许参与常规相邻合并，绝不做全历史剥离。
- **安全底线**：操作前必须创建离线 `git bundle` 备份，全程在隔离克隆的新分支上执行，完成后强制校验最终工作树字节级一致。
- **与 `retime-git-history` 的分工**：本流程严格保留锚点提交的原始作者、提交者与两类原始时间戳；若需求包含合成重排提交日期与开发节奏，改用 `retime-git-history`。

下文命令中的 `<skill-dir>` 指当前 `SKILL.md` 所在目录；`scripts/` 下的入口脚本通过 PEP 723 内联依赖由 `uv run` 独立执行，不依赖目标仓库的 Python 环境。

## Artifact Standards

三类阶段产物由 [contracts.py](scripts/contracts.py) 以 Pydantic v2（`schema_version: "1.0"`）强制约束：

1. **剥离路径清单（`/tmp/dead-and-temp-paths.txt`）**：UTF-8 LF，规范化相对路径字典序去重，硬不变量是与 `HEAD` 及 `Live Lineage` 交集为空。
2. **重写计划契约（`/tmp/compact-plan.yaml`，`CompactPlan` v1.0）**：
   - 顶层含 `reviewed: false` 门禁、`source_head`、`summary`（生成时快照，执行以 `groups` 为准）与 `groups`。
   - 硬不变量：所有 `groups` 的 `commits` 并集与 `git rev-list <source_head>` 完全一致（零重复、零遗漏）；`groups[].index` 唯一；所有 `keep`/`squash` 组锚点 `orig_idx` 严格递增；任意顺序反转的 commit 对路径完全不相交且无目录/文件前缀冲突；`keep`/`squash` 组 `message` 非空；执行前 `reviewed: true` 且无未处理 `needs_review`。
   - 元信息约定：每组原样继承**首条（锚点）commit** 的作者、提交者及两类原始日期（`GIT_AUTHOR_DATE` 与 `GIT_COMMITTER_DATE`），绝不修改或钳位任何日期；跨多作者自动附 `Co-authored-by:`。
3. **验收报告（`/tmp/compact-verify.yaml`，`VerificationReport` v1.0）**：记录 `tree_diff_empty`、`active_test_files_intact`、`empty_commits_created`、`date_mismatches`、`non_monotonic_committer_ts` 与 `warnings`；任一不变量失败时脚本以非零状态码退出。

## Phase A: 准备隔离环境与路径/大对象剥离（可选）

1. **建备份（并校验 bundle）、建隔离克隆并满足前置约束**：
   ```bash
   BACKUP_BUNDLE="../$(basename "$PWD")-backup-$(date +%Y%m%d-%H%M%S).bundle"
   git bundle create "$BACKUP_BUNDLE" --all
   git bundle verify "$BACKUP_BUNDLE"
   WORK_CLONE="/tmp/$(basename "$PWD")-rewrite"
   rm -rf "$WORK_CLONE"
   git clone --no-hardlinks "$PWD" "$WORK_CLONE"
   # 若 preflight 提示存在 merge commit 或 tag，先在 $WORK_CLONE 内查看并线性化/清理：
   # git -C "$WORK_CLONE" log --merges --oneline
   # git -C "$WORK_CLONE" rebase --root --committer-date-is-author-date  # 注意普通 rebase 会覆盖 COMMITTER_DATE；若需严格保留原两类 DATE，请用保留原始元信息的重放方式
   # git -C "$WORK_CLONE" tag -l | while IFS= read -r t; do git -C "$WORK_CLONE" tag -d "$t"; done
   ```
2. **若需剥离死路径/大对象，先盘点并仅审阅 `dead-and-temp-paths.txt`**：
   ```bash
   command -v git-filter-repo >/dev/null || { echo "请先安装 git-filter-repo（如 brew install git-filter-repo）"; exit 1; }
   uv run "<skill-dir>/scripts/analyze_and_plan.py" \
     --repo "$WORK_CLONE" \
     --paths-out /tmp/dead-and-temp-paths.txt \
     --plan-out /tmp/compact-plan-pre.yaml
   ```
   人工核对 `/tmp/dead-and-temp-paths.txt`：**默认只剥离死大对象（`>= 1 MiB`）与死临时/缓存/回归/旧测试产物**，不要把普通已退役业务代码或文档全量加入清单（体积收益极小，却会把混合历史提交抽成“空壳提交”并在 Phase B 诱发基于根目录配置/lockfile 等公共骨架文件的假重合误合并）。确认无误后执行并校验 `HEAD^{tree}` 零变化：
   ```bash
   PRE_TREE="$(git -C "$WORK_CLONE" rev-parse HEAD^{tree})"
   git -C "$WORK_CLONE" filter-repo --force \
     --paths-from-file /tmp/dead-and-temp-paths.txt \
     --invert-paths \
     --prune-empty=always
   test "$PRE_TREE" = "$(git -C "$WORK_CLONE" rev-parse HEAD^{tree})" || { echo "ERROR: Phase A 改变了 HEAD tree，立即中止"; exit 1; }
   ```

## Phase B: 同日拉回合并、语义审阅与重写

1. **生成待审重写计划**（只读，含 `preflight_check()`）：
   ```bash
   uv run "<skill-dir>/scripts/analyze_and_plan.py" \
     --repo "$WORK_CLONE" \
     --ref HEAD \
     --window 15 \
     --max-gap-hours 24 \
     --overlap 0.5 \
     --plan-out /tmp/compact-plan.yaml \
     --paths-out /tmp/dead-and-temp-paths-post.txt
   ```
   内置低影响规则：
   - **同日拉回合并（Pull-to-Merge，不无故换序）**：例如 `a b c d e`，仅当 `c` 满足合并条件且与中间所有提交（`b`）路径完全不相交时，才把 `c` 拉回并入 `a`（得到 `[a+c] b d e`）；未发生合并的提交严格保持原顺序，绝不为了聚类而交换 `b` 和 `c`。含 Rename（`R`）/Copy（`C`）或破坏性变更（`!`）的 commit 自动作为屏障。
   - **防滚雪球相邻合并**：与锚点及直接前驱双向比对重合度，跨类型或大组自动标 `needs_review: true`。
   - **先筛空提交、再识别成组 Net-Zero**：先剥离空 commit，再把短窗口（≤ 5 条、≥ 2 步）内 tree hash 回到先前状态的闭环聚合成单条多 commit `drop` 组（`needs_review: true`）。

2. **语义边界审阅与 Plan 定稿（人工 / Agent，仅审这一次）**：
   修订 `/tmp/compact-plan.yaml`：拆开同文件但不同意图的改动，独立保留里程碑与 `!` 破坏性变更，核对 `net-zero` 闭环，并逐项落实以下 3 条门禁：
   - **标题覆盖净变化**：所有 `squash` 组的 subject 必须概括整组净变化，不得无脑沿用首条 `commits[0].subject`。
   - **标题长度 ≤ 72 字符**：自动重写裸时间戳提交或合并标题时，subject 保持概括简短（≤ 72 字符），具体文件名与版本号放进 body。
   - **逐组审阅**：严禁批量把 `needs_review` 清零，必须逐组确认后再改为 `false` 并将顶层 `reviewed` 改为 `true`。

3. **契约预检与隔离执行**：
   ```bash
   uv run "<skill-dir>/scripts/apply_plan.py" \
     --repo "$WORK_CLONE" \
     --plan /tmp/compact-plan.yaml \
     --validate-only

   uv run "<skill-dir>/scripts/apply_plan.py" \
     --repo "$WORK_CLONE" \
     --plan /tmp/compact-plan.yaml \
     --branch rewritten \
     --report-out /tmp/compact-verify.yaml

   git -C "$WORK_CLONE" reflog expire --expire=now --all
   git -C "$WORK_CLONE" gc --prune=now --aggressive
   ```

## Verification & Delivery

1. **检查验收报告**：确认 `/tmp/compact-verify.yaml` 中 `tree_diff_empty: true`、`active_test_files_intact: true`、`date_mismatches: 0`、`non_monotonic_committer_ts: 0` 且无未处理 `warnings`。
2. **拉回源仓库复核与血缘抽检**（若演练期间源分支新增了提交，先在临时分支重放新增尾部提交再核对 `^{tree}`）：
   ```bash
   ORIG_BRANCH="$(git symbolic-ref --short HEAD)"
   git fetch -f "$WORK_CLONE" rewritten:refs/heads/rewritten-check
   # 若源分支未前进：
   test "$(git rev-parse "${ORIG_BRANCH}^{tree}")" = "$(git rev-parse 'rewritten-check^{tree}')"
   # 若源分支已在 CLONE_BASE_SHA 之后新增提交，先在演练分支重放再比对：
   # git checkout -b rewritten-cutover "$ORIG_BRANCH"
   # git rebase --onto rewritten-check --committer-date-is-author-date "$CLONE_BASE_SHA"
   # 注意：--committer-date-is-author-date 会将新增提交的 CommitDate 设为 AuthorDate；若需严格保留原两类 DATE，请用保留原始元信息的重放方式
   # test "$(git rev-parse "${ORIG_BRANCH}^{tree}")" = "$(git rev-parse 'rewritten-cutover^{tree}')"
   ```
   随后抽检 3–5 个核心现存文件的 `git log --follow --oneline` 与 `git blame`。
3. **体积与提交数对比**：汇报前后 commit 数量与 `git count-objects -vH` 体积变化。
4. **推送前二次确认**：`git-filter-repo` 默认会移除 `origin`；恢复远端并执行 `git push --force-with-lease` 前必须获得用户明确确认，并提醒清理已废弃的远端分支。

## Gotchas

- **Preflight 不通过时不要绕过**：若因存在 merge commit 或 tag 被拦截，先在 `$WORK_CLONE` 中清理或线性化后再跑脚本。
- **拆分 `reordered: true`（`[PULL]`）组时必须归位**：不能把含前拉提交的组就地拆成相邻两条 `keep`，必须将被拆出的非锚点提交按 `orig_idx` 放回原时间序位置，否则会破坏 committer 时间单调性（`apply_plan.py --validate-only` 会直接拦截）。
- **手工改 Plan 顺序触发 DAG 拦截**：审阅阶段手工调整顺序后务必先跑 `--validate-only`，拦截任何存在路径交集或目录/文件前缀冲突的非法重排。
- **避免 Phase A 全清普通死代码制造空壳提交**：`analyze_and_plan.py` 默认仅将死大对象和死临时/回归/测试路径纳入剥离清单（`--min-dead-edits 0`）；切勿无差别清空所有 `truly_dead` 路径，否则混合提交会被抽空为仅剩公共配置文件的空壳节点。
- **直接覆盖原分支或强推**：未备份、未通过 `VerificationReport` 校验前绝不覆写原分支，远端同步一律使用 `--force-with-lease`。
