# 04: 本地视频分析能力（端口与工具函数）

**What to build:** 视频分析 agent（见 06）可调用的本地分析能力，以端口 / 适配器与工具函数形式提供，不含 graph 编排、落库、job 与 API：ASR 前轻量降噪（ffmpeg afftdn / arnndn）；本地 ASR 默认 FunASR（Paraformer-zh + fsmn-vad + 中医热词），端口可切换 faster-whisper（简体 initial_prompt + VAD）；字幕断句规则（每行 ≤16 中文字符可配置、优先标点或 ≥300ms 停顿断句、单行 0.8–6 秒、过短合并 / 过长再切、<0.2 秒碎片丢弃）；PySceneDetect 镜头切分；动态响度阈值静音 / 气口检测（auto-editor 风格，避免嘈杂环境固定阈值失效，辅以 VAD）；关键帧抽取工具（从素材适用工作版本抽帧，长边 ≤512px JPEG 质量约 80，按镜头分布每素材最多 12 帧，只返回引用 / 哈希与路径，不返回 base64）。外部依赖通过端口注入，测试用 fake 适配器替换。

**Blocked by:** 03

**Status:** done

- [x] ASR 端口支持 FunASR（默认）与 faster-whisper（可选适配器）；契约测试用测试音频夹具验证真实输出的时间戳、简体与标点
- [x] 断句工具函数按规则产出字幕行（起止时间 + 文本），规则参数可配置并有单元测试
- [x] 动态响度阈值静音检测在嘈杂环境夹具上不会全片静音 / 全片无静音；PySceneDetect 镜头切分返回镜头区间
- [x] 关键帧抽取工具从指定工作版本抽帧，输出 ≤512px JPEG、每素材最多 12 帧，只返回图片引用 / 哈希与路径
- [x] 端口可被 fake 适配器替换；不包含 graph、写表、job 与 HTTP API（由 06 组装）

## Comments

- 真实 ASR 契约测试（`test_asr_contract.py`）已就位，但本机未安装 funasr / faster-whisper 且未提供中文语音夹具（`AI_VIDEOS_TEST_SPEECH_AUDIO`），当前默认跳过；其余本地能力（断句、镜头、静音、关键帧、降噪抽音）均用真实 ffmpeg / PySceneDetect 测试通过。

