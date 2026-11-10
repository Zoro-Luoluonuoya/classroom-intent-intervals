# ASR/分析线程解耦审查（旁路，未改主线程代码）

审查对象：`9d90549` 新增的 `Pipeline._iter_asr_decoupled`。本文件只记录问题，不改热路径代码。

## 发现

当同时满足以下条件时，生产线程的 `finally` 可能无法把 `done` 哨兵放入队列：

1. `outbox` 有界且已满；
2. 消费端处理一个片段超过 `0.5s`；
3. ASR 生产端随后抛出异常并进入 `finally`。

`finally` 使用 `outbox.put(("done", None), timeout=0.5)`；超时后直接放弃。消费端随后
取完队列里的最后一个片段，便永久阻塞在 `outbox.get()`，因为既没有 `done`，也没有再次
检查生产线程状态。

## 复现证据

临时脚本（合成 ASR，不调用真实接口）：`max_pending=1`，生产端产出 2 个片段后抛
`RuntimeError`，消费端每个片段 sleep 1 秒。结果：

```text
alive= True result= [0] pending= 0
```

即消费线程在 2 秒后仍未收到异常，事件循环卡死。该问题会影响真实失败路径：ASR 断连
或服务端异常时，课程可能不是 failed，而是挂住。

## 建议修法（供主线程选择）

- 不要用“有界队列里塞哨兵”承担控制信号；增加独立的 `threading.Event`（例如
  `producer_done`），消费端用带超时的 `get()`，每次超时检查 `producer_done` 与
  `producer_error`；
- 或在 `finally` 中阻塞等待 `done` 入队，确保消费端最终能排空；但这会让生产线程在
  背压时多等待一段，需要确认不会阻塞 ASR 的关闭流程；
- 新增回归测试：队列满、消费慢、生产端抛异常三条同时成立，断言消费端在有限时间内
  收到原始异常，而不是永久等待。

## 失败可观测性缺口

`pipeline_stats` 目前在成功路径才写入 manifest（`course_runner.py` 的正常完成分支）；
失败路径的 `_write_terminal_manifest` 不会带 `max_pending_segments`。因此 421.48 秒
失败后只能看到 ASR 错误，无法从 manifest 直接判断 ASR 是否真的在排队、队列高水位
是多少。建议失败路径也写入 `pipeline_stats`，至少包含 `max_pending_segments` 和
`pending_segments_at_end`，否则解耦是否有效只能靠重跑猜测。

## 验证状态

- 已跑：`python3 -m unittest tests.test_pipeline_decoupling tests.test_course_runner -v`，
  现有 4 条测试通过；现有测试没有覆盖上述三条件组合。
- 未改：`classroom_intent/pipeline.py`、测试和运行数据均未改动。
