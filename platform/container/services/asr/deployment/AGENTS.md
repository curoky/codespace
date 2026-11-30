# ASR Deployment

## Scope

拥有单场景部署输入与 GPU pipeline 图；修改部署先读对应场景的 `scheduler.yaml` 与
`models.env`。[measurements.json](measurements.json) 是历史数据，不代表当前预算或验证结论。

## Key Contracts

- 每次只部署一个场景，全部加载/预热 ready 后接收请求；切换前等待当前请求结束，不提交
  缺依赖的场景。Scheduler 配置只读挂载，device/mount/secret/publication 属于 Codespace
  配置，不由本模块管理。
- 手动部署使用 [test-asr](../../../../../.agents/skills/test-asr/SKILL.md)；
  Models/Scheduler 用专用 network，模型不发布 Host port，
  Scheduler 只发布 loopback。核对物理卡/容器 GPU 编号，只注入所需设备，不为填满卡加载模型。
- [figures](figures/) 表示代表性窗口的 HTTP 在途/实例等待/依赖，不是实测 GPU kernel
  时间线或内部排队，TP rank 属于同一实例；依赖/容量/placement 变化同步图，单纯 lock
  变化不重画，一次性生成脚本不入仓库。

### Validation

部署声明通过 review diff 核对 Recipe 依赖、模型选择、GPU placement 与 Scheduler 配置，
不从源码字符串或 AST 推断依赖。[tests](../tests/test_deployment.py) 验证模型启动选择与
缺失 placement 的失败边界；真实验证检查同时 ready/驻留、请求重叠、显存峰值、完整结果
与耗时。仅提交
[regression/run.py](../regression/run.py) 的对应场景，不用静态图或配置测试替代实测。
