# ASR Regression

## Scope

真实音频质量验收；语料/reference 读 [manifest.yaml](manifest.yaml)，评分由
[evaluate.py](evaluate.py) 生成，来源记录在 [provenance.json](provenance.json)。

## Key Contracts

- 混音 SA-CER/DER 可全局排列 speaker，双轨不可排列掩盖轨道交换；双轨以逐轨 CER/
  固定身份 SA-CER 为主，审计 channel/segment/token，避免 overlap 排序误导全局 CER。
  DER 保留 overlap、零 collar；双轨 transcript timing 不与 meeting forced-alignment 混用。
- 完整基线覆盖 manifest 全部场景/候选及日常共享容量并发路径，单 Recipe 只定位问题。
  审计状态、正文、时间、身份、flags、raw、revision/参数，不修饰 null 或异常标记。
- 不手改 results/metrics，不用模拟响应证明质量；全场景审查后才替换基线并更新 provenance。
  实验日志在仓库外，优化需重复实测，一轮结果不证明稳定性或当前代码。

## Run & Validate

[prepare.py](prepare.py) 准备语料，`--check` 仅检查已有 cache；按
[Deployment](../deployment/AGENTS.md) 确认匹配场景 ready 后运行 [run.py](run.py)，再离线评分。
逐场景切换完成基线，保留 trace 和分阶段耗时，并发阶段耗时不能相加为批次耗时。

下载、音频上传与覆盖都是显式操作，不用于文档检查。run 会替换对应结果目录，evaluate
会写 metrics（含 `--markdown`）；失败可留下部分/新旧混合产物，不作为完整基线。
