from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import REPO_ROOT, Settings


def test_settings_defaults():
    settings = Settings(_env_file=None)

    assert settings.api_prefix == "/api/v1"
    assert settings.max_clips_per_project == 20
    assert settings.min_clip_duration_seconds == 15
    assert settings.max_clip_duration_seconds == 180
    assert settings.llm_primary_provider == "qwen"
    assert settings.llm_backup_provider == "doubao"
    assert settings.llm_max_retries == 2
    assert settings.qwen_base_url == "https://dashscope.aliyuncs.com/compatible-mode/v1"
    assert settings.qwen_model == "qwen3-vl-plus"
    assert settings.doubao_base_url == "https://ark.cn-beijing.volces.com/api/v3"
    assert settings.doubao_model == "doubao-seed-2-2-turbo-261215"


def test_settings_reads_prefixed_env_vars(monkeypatch):
    monkeypatch.setenv("AI_VIDEOS_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("AI_VIDEOS_LLM_TIMEOUT_SECONDS", "12.5")
    monkeypatch.setenv("AI_VIDEOS_DOUBAO_API_KEY", "test-key")

    settings = Settings(_env_file=None)

    assert settings.log_level == "DEBUG"
    assert settings.llm_timeout_seconds == 12.5
    assert settings.doubao_api_key == "test-key"


def test_settings_rejects_invalid_number(monkeypatch):
    monkeypatch.setenv("AI_VIDEOS_MAX_CLIPS_PER_PROJECT", "many")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_relative_storage_root_is_resolved_against_repo_root():
    settings = Settings(_env_file=None, storage_root="storage")
    assert settings.storage_root == (REPO_ROOT / "storage").resolve()

    absolute = REPO_ROOT / "abs-storage"
    settings_abs = Settings(_env_file=None, storage_root=str(absolute))
    assert settings_abs.storage_root == absolute
