import os
from pathlib import Path
from typing import Any, ClassVar, Literal, Optional

from pydantic import BaseModel, Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict, YamlConfigSettingsSource
import yaml

from excel_agent.core.exceptions import ConfigError
from excel_agent.core.logging import get_logger

logger = get_logger(__name__)

class LLMConfig(BaseModel):
    """LLM 配置。"""
    provider: Literal["openai", "anthropic"] = "openai"
    api_key: Optional[SecretStr] = None
    base_url: Optional[str] = None
    model: str = "deepseek-flash"
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tokens: int = Field(default=4096, gt=0)
    timeout_seconds: float = Field(default=60.0, gt=0)

class AgentConfig(BaseModel):
    max_iterations: int = Field(default=10, gt=0)
    max_schema_sample_rows: int = Field(default=5, ge=0)
    max_tool_retries: int = Field(default=2, ge=0)

class SessionConfig(BaseModel):
    backend: Literal["memory", "redis", "sqlite"] = "memory"
    redis_url: str | None = None
    ttl_seconds: int = Field(default=3600, gt=0)

class AppConfig(BaseSettings):
    """根配置：优先级 init > env > .env > YAML > defaults。"""
    model_config = SettingsConfigDict(
        env_prefix="EXCEL_AGENT_",
        env_nested_delimiter="__",
        env_nested_max_split=1,               # 关键：防止 LLM__API_KEY 被拆成 llm.api.key
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",                       # 忽略 .env 中属于其他组件的 key
        case_sensitive=False,
    )
    
    llm: LLMConfig = Field(default_factory=LLMConfig)
    session: SessionConfig = Field(default_factory=SessionConfig)
    agent: AgentConfig = Field(default_factory=AgentConfig)

CONFIG_ENV = "EXCEL_AGENT_CONFIG"
DEFAULT_CONFIG_PATH = Path("configs/default.yaml")

def _resolve_config_path(config_path: str | Path | None) -> Path | None:
    """按优先级解析配置文件路径：显式参数 > 环境变量 > 默认路径。不存在时返回 None。"""
    candidate: Path | None = None

    if config_path is not None:
        candidate = Path(config_path)
    elif (env_value := os.getenv(CONFIG_ENV)) is not None:
        candidate = Path(env_value)
    elif DEFAULT_CONFIG_PATH.exists():
        candidate = DEFAULT_CONFIG_PATH

    if candidate is None:
        return None

    if not candidate.exists():
        # 显式指定的路径不存在 → 必须报错；默认路径不存在 → 静默跳过
        if config_path is not None or os.getenv(CONFIG_ENV) is not None:
            raise ConfigError(
                f"config file not found: {candidate}",
                code="config_file_not_found",
            )
        return None

    if not candidate.is_file():
        raise ConfigError(f"config path is not a file: {candidate}", code="config_path_invalid")

    return candidate

def _to_config_error(exc: ValidationError) -> ConfigError:
    """把 Pydantic 校验错误压缩成可读的领域异常，保留 errors() 供排查。"""
    details = [
        f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}"
        for err in exc.errors()
    ]
    return ConfigError(
        "invalid configuration:\n" + "\n".join(f"  - {d}" for d in details),
        code="config_validation_failed",
        details=details,
    )

def _load_yaml_dict(path: Path) -> dict[str, Any]:
    """读取 YAML；解析失败或根不是 mapping 时抛 ConfigError。"""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {path}: {exc}", code="config_yaml_invalid") from exc
    except OSError as exc:
        raise ConfigError(f"cannot read config file {path}: {exc}", code="config_read_failed") from exc

    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(
            f"config root must be a mapping, got {type(raw).__name__} in {path}",
            code="config_root_not_mapping",
        )
    return raw

def load_config(config_path: str | Path | None = None) -> AppConfig:
    """加载并校验应用配置。

    优先级（高 → 低）：
      1. .env 文件
      2 指定/默认 YAML 文件
    """
    path = _resolve_config_path(config_path)
    if path is None:
        logger.info("no config file resolved;")
        try:
            return AppConfig()
        except ValidationError as exc:
            raise _to_config_error(exc) from exc

    yaml_dict = _load_yaml_dict(path)
    logger.info("loading config from %s (top-level keys=%s)", path, list(yaml_dict))

    # 动态子类：把 yaml_file 绑定到本次路径，并调整源优先级

  # 动态子类：把 yaml_file 绑定到本次路径，并调整源优先级
    class _RuntimeConfig(AppConfig):
        _yaml_data: ClassVar[dict[str, Any]] = yaml_dict

        @classmethod
        def settings_customise_sources(
            cls,
            settings_cls: type[BaseSettings],
            init_settings: PydanticBaseSettingsSource,
            env_settings: PydanticBaseSettingsSource,
            dotenv_settings: PydanticBaseSettingsSource,
            file_secret_settings: PydanticBaseSettingsSource,
        ) -> tuple[PydanticBaseSettingsSource, ...]:
            return (
                init_settings,
                env_settings,
                dotenv_settings,
                # 显式关键字传 yaml_data，不走 yaml_file 的二次读取
                YamlConfigSettingsSource(settings_cls, yaml_data=cls._yaml_data),
            )

    try:
        return _RuntimeConfig()
    except ValidationError as exc:
        raise _to_config_error(exc) from exc