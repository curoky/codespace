# Transcription

## Scope

[Client](client/asr.py) 提交音频并保留声道/时间轴，[Scheduler](scheduler/) 编排 Recipe，
[Models](models/) 提供常驻推理。模型组合以真实音频结果决定。

## Key Contracts

- Recipe 自有算法、参数和调用顺序，不互调或共享 pipeline；共享层只限音频、HTTP、
  数据和 [execution](execution.py)。提示词、上游协议和解析归 serving。新增 Recipe
  同步登记、场景默认项、回归和 CLI；未指定 Recipe 时跑全部候选。
- Scheduler 不管理模型进程；实例额度跨请求/Recipe 共享，不加 GPU 级互斥。
  CPU 准备和在途文件有界。两个服务不共享请求目录，可单独替换 Scheduler；
  失败显式报告，不自动重试或换模型。
- 模型各自锁依赖；构建时安装独立环境、以 hardlink 去重并编译 s6 graph。运行期不安装依赖
  或按请求装卸模型。权重锁 revision，权重与 cache 不入镜像；保留非 root 推理和固定引擎配置。
- 不混音、删静音或复制模型前处理。分轨已同步，channel 0/1 固定 S01/S02，
  独立识别、不做 diarization，保留 overlap。Recipe 还原原始时间轴；
  时间缺失保留 null/标记，speaker label 只在单次调用内有效。
- segment 覆盖实际 token 区间，截断不算成功；标点处理不得改正文，改字时保留原文和
  warning。保留 revision、参数、raw evidence 与 trace。
- Client 的 `--overwrite` 替换整个对应结果目录，不影响权重或 cache。收到部分成功的响应也会
  写出结果并返回失败，不能把一批输出视为事务。

## Deployment

[场景声明](deployment/) 拥有 Scheduler 依赖、模型选择与 placement；measurements 是历史实测。
一次只部署一个匹配场景，逐个确认选中模型预热 ready 再发请求，切换前排空；Scheduler health 只说明 API 可用。
控制面管理设备、挂载、secret 和 publication；按 [test-asr](../../../.agents/skills/test-asr/SKILL.md)
做本地验证时不发布 Models 端口，Scheduler 只发布 loopback，核对 GPU 编号且只注入所需设备。
依赖、容量或 placement 变动同步 [figures](deployment/figures/)；图表示请求在途和等待，不是 GPU kernel 时间线。

## Regression

[Manifest](regression/manifest.yaml) 定义语料、reference 与候选；用 [run.py](regression/run.py) 跑场景、
[evaluate.py](regression/evaluate.py) 生成指标。混音 SA-CER/DER 可全局匹配说话人，双轨用逐轨 CER 和固定身份；
DER 保留 overlap、零 collar，不混用双轨 timing 与 meeting forced alignment。
完整基线覆盖所有声明场景、候选和共享容量并发路径，审计正文、身份、时间、异常标记、evidence
与 trace 后才更新 [provenance](regression/provenance.json)。`run.py` 会上传语料并传 `--overwrite`；
`evaluate.py` 写指标。不手改结果或指标，不为文档检查运行回归；部分产物不能作为完整基线。

## Validation

[协议](protocol.py) 或 execution 变更覆盖两个镜像、CLI 与受影响 Recipe；s6 变更检查选择、
依赖和进程复用。依赖变更验证实际 import、hardlink 与权重未打包。质量和并发以真实音频
端到端耗时、吞吐与显存峰值判断，不累加并行阶段耗时，不以模拟响应或单次结果代替实测。
