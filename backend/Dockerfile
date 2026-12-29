FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# 视频处理依赖：ffmpeg（含 ffprobe / libass）+ 中文字体（字幕烧录不能变方块）
# 后续 ticket 会补充 faster-whisper / OpenCV / PySceneDetect 模型预下载与缓存卷
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
COPY app ./app

RUN pip install .

EXPOSE 7777

# 容器内必须监听 0.0.0.0，对外暴露范围由 compose 绑定地址控制
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "7777"]
