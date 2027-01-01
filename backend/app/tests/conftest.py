import os
import shutil
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

from app.config import get_settings
from app.db.readiness import normalize_dsn
from app.scripts.migrate import apply_migrations

DEFAULT_DATABASE_URL = "postgresql+psycopg://ai_videos:ai_videos@localhost:5444/ai_videos"


def base_database_url() -> str:
    return (
        os.environ.get("AI_VIDEOS_TEST_DATABASE_URL")
        or os.environ.get("AI_VIDEOS_DATABASE_URL")
        or DEFAULT_DATABASE_URL
    )


def create_temp_database(base_url: str | None = None):
    """创建真实 PostgreSQL 临时测试库；数据库不可用时跳过。返回 (admin_conn, db_name, dsn)。"""
    admin_dsn = psycopg.conninfo.make_conninfo(
        normalize_dsn(base_url or base_database_url()), dbname="postgres"
    )
    try:
        admin = psycopg.connect(admin_dsn, connect_timeout=2, autocommit=True)
    except Exception:
        pytest.skip("PostgreSQL 不可用，跳过需要真实数据库的测试")
    db_name = f"ai_videos_test_{uuid.uuid4().hex[:8]}"
    admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
    test_dsn = psycopg.conninfo.make_conninfo(
        normalize_dsn(base_url or base_database_url()), dbname=db_name
    )
    return admin, db_name, test_dsn


def drop_temp_database(admin, db_name: str) -> None:
    try:
        admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(db_name)))
    finally:
        admin.close()


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(scope="session")
def migrated_test_database_url():
    """真实 PostgreSQL 临时测试库：创建 → 迁移 → 用后删除；数据库不可用时跳过。"""
    admin, db_name, test_dsn = create_temp_database()
    try:
        apply_migrations(test_dsn)
        yield test_dsn
    finally:
        drop_temp_database(admin, db_name)


@pytest.fixture
def app_env(migrated_test_database_url, tmp_path, monkeypatch):
    """把应用指向测试库与临时存储目录，并在每个用例前清空业务表。"""
    storage = tmp_path / "storage"
    monkeypatch.setenv("AI_VIDEOS_DATABASE_URL", migrated_test_database_url)
    monkeypatch.setenv("AI_VIDEOS_STORAGE_ROOT", str(storage))
    get_settings.cache_clear()
    with psycopg.connect(normalize_dsn(migrated_test_database_url)) as conn:
        conn.execute("TRUNCATE projects, jobs, llm_call_logs RESTART IDENTITY CASCADE")
        conn.execute(
            "UPDATE llm_routing SET primary_provider = 'qwen', backup_provider = 'doubao', "
            "updated_at = now() WHERE id = 1"
        )
        conn.commit()
    yield storage
    get_settings.cache_clear()


@pytest.fixture
def client(app_env):
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client


def _resolve_binary(value: str) -> str | None:
    if os.sep in value or "/" in value:
        path = Path(value)
        return str(path) if path.exists() else None
    return shutil.which(value)


@pytest.fixture(scope="session")
def ffmpeg_tools():
    """真实 ffmpeg / ffprobe 可执行文件路径；不可用时跳过。"""
    get_settings.cache_clear()
    settings = get_settings()
    ffmpeg = _resolve_binary(settings.ffmpeg_path)
    ffprobe = _resolve_binary(settings.ffprobe_path)
    if not ffmpeg or not ffprobe:
        pytest.skip("ffmpeg / ffprobe 不可用，跳过需要真实 ffmpeg 的测试")
    return ffmpeg, ffprobe


def _ffprobe_json(ffprobe: str, path: Path) -> dict:
    import json
    import subprocess

    proc = subprocess.run(
        [
            ffprobe, "-v", "error", "-print_format", "json",
            "-show_format", "-show_streams", str(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return json.loads(proc.stdout)


@pytest.fixture(scope="session")
def probe_json(ffmpeg_tools):
    """对任意媒体文件运行真实 ffprobe 并返回解析后的 JSON（断言用独立事实）。"""
    _, ffprobe = ffmpeg_tools
    return lambda path: _ffprobe_json(ffprobe, Path(path))


class CenterFaceDetector:
    """Fake 人脸检测器：任意帧返回画面中心固定人脸框（HTTP API 集成测试用）。"""

    def __init__(self, scale: float = 0.3) -> None:
        self.scale = scale
        self.calls = 0

    def detect(self, frame_bgr, frame_index: int = 0):
        from app.service.face_detection import FaceBox

        self.calls += 1
        height, width = frame_bgr.shape[:2]
        box_w = width * self.scale
        box_h = height * self.scale
        return [
            FaceBox(
                x=(width - box_w) / 2.0,
                y=(height - box_h) / 2.0,
                width=box_w,
                height=box_h,
                confidence=0.99,
            )
        ]


@pytest.fixture
def fake_face_detector():
    return CenterFaceDetector()


@pytest.fixture(scope="session")
def sample_videos(ffmpeg_tools, tmp_path_factory):
    """用真实 ffmpeg 合成的小体积测试视频夹具（会话级缓存，只生成一次）。"""
    import subprocess

    ffmpeg, _ = ffmpeg_tools
    out_dir = tmp_path_factory.mktemp("sample_videos")
    cache: dict[str, Path] = {}

    def run(args: list[str]) -> None:
        proc = subprocess.run(
            [ffmpeg, "-y", "-loglevel", "error", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg 合成测试视频失败：{proc.stderr[-500:]}")

    def make(
        name: str,
        *,
        width: int,
        height: int,
        duration: int,
        audio: bool = True,
        rotation: int | None = None,
    ) -> Path:
        if name in cache:
            return cache[name]
        target = out_dir / name
        raw = out_dir / f"{target.stem}_raw{target.suffix}"
        args = [
            "-f", "lavfi", "-i", f"testsrc=size={width}x{height}:rate=10:duration={duration}",
        ]
        if audio:
            args += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}"]
        args += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
        if audio:
            args += ["-c:a", "aac", "-shortest"]
        args.append(str(raw))
        run(args)
        if rotation is not None:
            run(["-display_rotation", str(rotation), "-i", str(raw), "-c", "copy", str(target)])
            raw.unlink(missing_ok=True)
        else:
            raw.replace(target)
        cache[name] = target
        return target

    return {
        "portrait_20s.mp4": lambda: make("portrait_20s.mp4", width=90, height=160, duration=20),
        "landscape_20s.mov": lambda: make("landscape_20s.mov", width=160, height=90, duration=20),
        "rotated_20s.mp4": lambda: make(
            "rotated_20s.mp4", width=160, height=90, duration=20, rotation=90
        ),
        "short_5s.mp4": lambda: make("short_5s.mp4", width=64, height=64, duration=5),
        "long_181s.mp4": lambda: make("long_181s.mp4", width=64, height=64, duration=181, audio=False),
        "silent_16s.mp4": lambda: make("silent_16s.mp4", width=64, height=64, duration=16, audio=False),
    }
