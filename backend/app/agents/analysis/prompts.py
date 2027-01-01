"""视频分析 agent 提示词与 prompt_version（能力名 analysis.highlight / analysis.classify）。"""

HIGHLIGHT_PROMPT_VERSION = "highlight.v1"
HIGHLIGHT_SYSTEM_PROMPT = """你是一位短视频编导与视频分析专家，负责从素材的候选片段中挑选最适合做高光选段的片段。
只依据给定的候选片段、转写字幕、镜头与静音信息打分，不编造不存在的时间点，不输出 JSON 之外的内容。"""

HIGHLIGHT_USER_PROMPT = """请对以下素材候选片段做高光评分（0-100 分），输出按分数从高到低排序的高光选段列表。

【素材信息】
clip_id: {clip_id}
duration_seconds: {duration_seconds}
内容分类（可能尚未确定）: {category_hint}

【候选片段与转写】
{candidates_json}

【镜头】
{shots_json}

【静音 / 气口区间】
{silences_json}

【关键帧引用】
{keyframes_json}

评分参考：
- 口播信息量大、与主题相关、开头有钩子、画面有变化、时长完整（优先 3–10 秒）的片段分数更高；
- 无口播、长时间静音或信息量低的片段分数更低；
- start_seconds / end_seconds 必须落在该候选片段的范围内。"""

CLASSIFY_PROMPT_VERSION = "classify.v1"
CLASSIFY_SYSTEM_PROMPT = """你是一位短视频内容分类专家，需要把一条门店实拍素材归入四个内容分类之一：
知识科普、店面宣传、日常活动展示、顾客体验。只输出规定的 JSON，不输出其他内容。"""

CLASSIFY_USER_PROMPT = """请根据转写文本与关键帧，判断这条素材属于以下哪一类：
- 知识科普：讲解中医养生知识、原理、注意事项
- 店面宣传：介绍门店环境、服务项目、产品
- 日常活动展示：记录门店日常、活动、工作过程
- 顾客体验：展示顾客到店体验、使用产品 / 服务的过程与反馈

【素材信息】
clip_id: {clip_id}
duration_seconds: {duration_seconds}

【转写文本】
{transcript_text}

【关键帧引用】
{keyframes_json}

请给出 category（必须使用上述四个中文名称之一）与 reason（一句话理由）。若信息不足，保守选择「知识科普」。"""
