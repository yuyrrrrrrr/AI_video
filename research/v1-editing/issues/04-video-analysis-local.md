# 04: 视频分析流水线（本地部分）

**What to build:** 对 ready 素材自动执行（也可手动重新触发）的视频分析任务：ASR 前轻量降噪（ffmpeg afftdn / arnndn）；本地 ASR 默认 FunASR（Paraformer-zh + fsmn-vad + 中医热词），端口可切换 faster-whisper（简体 initial_prompt + VAD）；字幕按断句规则切分（每行 ≤16 中文字符、标点或 ≥300ms 停顿断句、单行 0.8–6 秒、过短合并 / 过长再切）；PySceneDetect 镜头切分；动态响度阈值静音 / 气口检测（auto-editor 风格，避免嘈杂环境固定阈值失效，辅以 VAD）；分析结果持久化（字幕行、镜头、静音区间）；分析状态（排队 / 分析中 / 完成 / 失败）与失败重试；API 与前端查看每条素材的字幕、镜头、静音结果。

**Blocked by:** 03

**Status:** ready-for-agent

- [ ] ready 素材自动排队分析；可手动重新触发；失败可重试；分析状态落库（source_clips.analysis_status: idle / pending / running / succeeded / failed）对前端可见，并可通过 jobs(project_id, kind, status) 查询任务详情
- [ ] 降噪 → ASR → 断句规则产出字幕行（起止时间 + 文本）；镜头区间、静音区间写入数据库并可经 API 查询
- [ ] ASR 端口支持 FunASR（默认）与 faster-whisper（可选适配器）；HTTP API 集成测试使用 fake ASR 适配器；契约测试用测试音频夹具验证真实输出的时间戳、简体与标点
- [ ] 动态响度阈值静音检测在嘈杂环境夹具上不会全片静音 / 全片无静音；PySceneDetect 镜头切分结果进入同一流程
- [ ] 前端可按素材查看转写文本、镜头与静音结果
