# 06: 视频分析 agent

**What to build:** 视频分析 agent（`backend/app/agents/analysis/`，五文件约定见 12）与 `analyze` job 集成：LangGraph 线性 8 节点链 `load_context → transcribe → detect_shots → detect_silences → build_candidates → score_highlights → classify → save`，一次 graph run 对应一条 ready 素材，失败重试为 `jobs` 驱动整个 graph 重跑。本地节点调用 04 的端口 / 工具函数；`build_candidates` 构造候选片段并从该素材适用的工作版本抽取关键帧（打码版素材用打码版帧，未打码素材用原版帧；长边压到 ≤512px JPEG、按镜头分布每素材最多 12 帧；请求只带引用 / 哈希不带 base64）。`score_highlights`（大模型工厂能力 `analysis.highlight`）输出有序选段（素材、起止秒、分数、理由）；`classify`（能力 `analysis.classify`）逐条素材输出四类之一（知识科普 / 店面宣传 / 日常活动展示 / 顾客体验）及理由；`save` 写业务表（`transcript_lines` / `clip_shots` / `clip_silences` / `clip_highlights` / `source_clips` 分类与来源）。高光评分兜底为本地启发式确定性评分（语音密度、音量、镜头变化频率、片段时长），内容分类兜底固定「知识科普」并标记来源 fallback；记录来源（llm / fallback / manual）并在界面标记降级；内容分类可手动修改。分析状态（`source_clips.analysis_status`：idle / pending / running / succeeded / failed）自动排队、手动重新触发、失败重试。前端展示字幕、镜头、静音、高光结果与分类并支持修改。

**Blocked by:** 04, 05, 12

**Status:** ready-for-agent

- [ ] `app/agents/analysis/` 五文件齐全且 graph 可编译；一次 `analyze` job 跑通 8 节点链并把字幕行、镜头、静音、高光、分类与来源写入业务表（未分析前分类与来源为 NULL），来源字段正确（llm / fallback / manual）
- [ ] 需要打码的素材发送给模型的关键帧来自打码版素材；request_payload 只存关键帧引用 / 哈希与文本摘要，不存 base64 原图
- [ ] 主力与备模型都失败时：高光回退到启发式评分且结果确定可复现，内容分类固定「知识科普」，界面显示降级标记
- [ ] 手动修改内容分类后持久化，来源变为 manual，并用于后续提示语判断
- [ ] ready 素材自动排队分析；可手动重新触发；失败可重试并可见（analysis_status 与 jobs(project_id, kind, status) 查询）
- [ ] HTTP API 集成测试使用 fake 大模型 / fake ASR 适配器验证全链路；启发式评分与兜底逻辑的测试通过；前端可按素材查看转写文本、镜头、静音、高光与分类
