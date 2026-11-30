# ASR Regression

## Scope

拥有真实音频质量验收与基线审查；语料与 reference 约定读 [manifest.yaml](manifest.yaml)，
[metrics.json](metrics.json) 由 evaluate 生成，[provenance.json](provenance.json) 记录来源。

## Key Contracts

- 混音 SA-CER/DER 可全局排列 speaker，双轨不可排列掩盖轨道交换；双轨正文以逐轨 CER/
  固定身份 SA-CER 为主并审计 channel/segment/token，全局 CER 受 overlap 排序影响。
  DER 保留 overlap、零 collar；双轨 DER 来自含段内静音的 transcript timing，不与
  meeting 的 forced-alignment 口径混同。
- manifest 与场景登记一致，完整基线执行全部候选并使用日常共享容量并发路径；单 Recipe
  只定位问题。审计状态/正文/时间/unknown speaker/flags/raw/revision/参数，null/标记不修饰。
  区分 Client prepare/request 与 server/模型等待/推理，并发耗时不能相加为批次耗时。
- 不手工编辑 results/metrics 或用模拟响应证明质量；全场景结构/质量审查后才替换基线并
  更新 provenance，实验日志在仓库外。一轮实测不证明稳定性/当前代码，优化需重复实测。

## Main Flows

[prepare.py](prepare.py) 根据 manifest 准备 cache，`--check` 只检查已有 cache。
按 [Deployment](../deployment/AGENTS.md) 部署匹配场景并确认 ready 后，显式执行
[run.py](run.py) 的 `--scenario`/`--server`，由 [evaluate.py](evaluate.py) 评分并展示指标。
逐场景切换完成全量基线，revision/参数/trace/准备耗时保留在 results 中；审查后更新
provenance。下载、上传和结果覆盖都是显式操作，不用于文档检查。

## External Interactions & Side Effects

- **Reads**：prepare 读 manifest/已有 audio，run 读场景 cache/选择，evaluate 读 manifest、
  reference/results，不用历史 metrics 评分。
- **Writes**：prepare 在 manifest 路径发布校验后的 audio，有效 cache 复用，无效旧目标
  要求 `--overwrite`；run 让 Client 删除并替换对应输入的结果目录，evaluate 替换 `--output`
  指定 metrics，`--markdown` 仍写文件。provenance 在审查后同步，不由脚本自动生成。
- **Network**：prepare 从 manifest 的 Hugging Face/Internet Archive HTTPS source 下载并
  跟随重定向，仅提取声明 member；run 向 `--server` 上传音频/文件名/选项，evaluate 离线。
  脚本不部署模型或修改系统配置。
- **Results & Failure**：prepare 校验后才替换 audio，下载目录退出清理，转换失败/中断可
  遗留同级 `.partial`，下次准备清理候选。run 非整批事务，失败可留下新旧混合结果；
  evaluate 无自动回滚，不能把部分产物当完整基线。
