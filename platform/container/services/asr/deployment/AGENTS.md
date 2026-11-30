# ASR Deployment

## Scope

单场景部署输入与 pipeline 图；当前依赖/placement 读场景的 `scheduler.yaml`、`models.env`，
[measurements.json](measurements.json) 只记录历史测量。

## Key Contracts

- 每次只部署一个场景，全部加载/预热 ready 后接请求，切换前等待请求结束；不向缺依赖
  的部署发送其他场景。Scheduler 配置只读，device/mount/secret/publication 归控制面。
- 手动部署按 [test-asr](../../../../../.agents/skills/test-asr/SKILL.md)：专用 network，
  Models 不发布 Host port，Scheduler 只发布 loopback；核对物理/容器 GPU 编号，只注入所需设备。
- [figures](figures/) 表示 HTTP 在途、容量等待和依赖，不是 GPU kernel 时间线；TP rank
  属于同一实例。依赖/容量/placement 变化同步图，单纯 lock 变化不重画。

声明 review 不用源码/AST 推断依赖。实测检查启动选择、同时 ready/驻留、并发、显存峰值
和完整结果；只提交匹配的 regression 场景，
配置检查或示意图不能替代实测。
