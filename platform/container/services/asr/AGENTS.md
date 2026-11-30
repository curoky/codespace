# ASR

## Scope

[Client](client/asr.py) 保留声道/时间轴并提交音频，[Scheduler](scheduler/) 编排独立 Recipe，
[Models](models/) 提供常驻推理；模型质量与组合依据真实音频，不按名称排名。

## Key Contracts

- Recipe 各自拥有算法与调用顺序，允许重复，不互调/读取对方定稿；共享层只限音频、
  HTTP、数据、trace/execution，不抽公共 pipeline、DAG 或插件框架。大文件在本方案内拆分。
- 算法参数归 Recipe，提示词/上游协议/解析归 serving；Scheduler 不导入部署或启停模型，
  Models 不选 Recipe。新增方案同步登记、场景默认项、回归与 CLI，省略列表执行全部候选。
- 只等待真实依赖/容量，实例额度跨请求/Recipe 共享，不加 GPU 级互斥；CPU 准备与在途
  文件有界。并发以端到端耗时、吞吐与显存峰值验收，不累加并发阶段耗时。
- 模型环境、lock、启动配置独立，graph/依赖构建期完成并 hardlink 去重；权重固定 revision，
  权重/cache 不入 image，保留非 root 推理。运行期不安装依赖或按请求装卸模型，副本复用
  固定引擎配置，场景差异用 endpoint/参数表达，不修改全局状态或透传任意引擎配置。
- Client 不混音、删静音或复制模型前处理。分轨须已同步，channel 0/1 固定 S01/S02，
  独立识别且不做 diarization，保留 overlap；不猜测串音、身份或修正漂移。
- Recipe 将模型相对时间映射回原始时间轴，speaker label 仅在本次调用有效；segment
  包围实际 token 区间，缺失时间保留 null/标记。标点只改标点/空白，改字保留正文和 warning，
  截断不算成功，保留 revision/参数/raw evidence/trace。
- Scheduler/Models 不共享请求目录；Scheduler 可独立替换。失败显式报错并人工重跑，
  不增加持久队列、替代模型或通用重试层。Client overwrite 删除整个对应结果目录，
  部分失败保留产物并返回失败，不删除权重/cache，不把输出视为整批事务。

## Validation

协议与任务生命周期读 [protocol.py](protocol.py)/[execution.py](execution.py)；部署前读
[Deployment](deployment/AGENTS.md)，质量与基线读 [Regression](regression/AGENTS.md)。
Scheduler health 不代表模型 ready；历史数据与固定输入都不保证当前行为或 GPU 逐位一致。

Recipe 变化验证真实场景；serving/协议变化覆盖两端、CLI 与全部受影响方案，输入适配
覆盖轨道/时间映射；s6 变化验证选择、依赖与进程复用。artifact/依赖变化构建受影响 image，
检查 import、无权重和 hardlink；协议/execution 变化验证两个 image。真实音频/GPU 按
[test-asr](../../../../.agents/skills/test-asr/SKILL.md)，只清理本次容器，不停其他任务。
