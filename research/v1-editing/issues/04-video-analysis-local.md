# 04: 视频分析流水线（本地部分）

**What to build:** 对 ready 素材自动执行（也可手动重新触发）的视频分析任务：本地 faster-whisper 中文转写输出带时间戳的字幕行；PySceneDetect 镜头切分；ffmpeg 静音 / 气口检测；分析结果持久化（字幕行、镜头、静音区间）；分析状态（排队 / 分析中 / 完成 / 失败）与失败重试；API 与前端查看每条素材的字幕、镜头、静音结果。

**Blocked by:** 03

**Status:** ready-for-agent

- [ ] ready 素材自动排队分析；可手动重新触发；失败可重试；状态对前端可见
- [ ] 转写字幕行（起止时间 + 文本）、镜头区间、静音区间写入数据库并可经 API 查询
- [ ] HTTP API 集成测试中使用 fake ASR 适配器；ASR 契约测试用测试音频夹具验证真实 faster-whisper 输出的时间戳与文本格式
- [ ] ffmpeg 静音检测与 PySceneDetect 镜头切分结果进入同一分析流程
- [ ] 前端可按素材查看转写文本、镜头与静音结果
