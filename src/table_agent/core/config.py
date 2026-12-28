from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict, YamlConfigSettingsSource

class LLMConfig(BaseModel):
    """LLM 配置"""
    provider: Literal["openai", "anthropic"]
    api_key: Optional[SecretStr] = None
    base_url: str
    model: str = "deepseek-flash"
    temperature: float
    max_tokens: int
    timeout_seconds: int
    max_retries: int

class AgentConfig(BaseModel):
    max_iterations: int
    max_tool_retries: int

class SessionConfig(BaseModel):
    backend: Literal["memory", "redis", "sqlite"] = "sqlite"
    redis_url: str | None = None
    sqlite_path: Path = Path("./data/sessions.db")
    ttl_seconds: int = Field(default=3600, gt=0)

class TablesConfig(BaseModel):
    storage_dir: Path = Path("./data/tables")
    max_file_size_mb: int = Field(default=50, gt=0)
    allowed_extensions: list[str] = Field(default_factory=lambda: [".csv", ".xlsx"])

class PromptsConfig(BaseModel):
    dir: Path = Path("./configs/prompts")
    system: str = "table_agent_system"

class S3Config(BaseModel):
    bucket_name: str
    region: str = "us-east-1"
    endpoint_url: str | None = None
    user_agent: str | None = None
    access_key: Optional[SecretStr] = None
    secret_key: Optional[SecretStr] = None

class AppConfig(BaseSettings):
    """只配置 yaml_file 不会自动读取 YAML，必须在 settings_customise_sources() 中显式加入 YamlConfigSettingsSource(settings_cls)"""
    model_config = SettingsConfigDict(
        yaml_file="configs/default.yaml",
        env_nested_delimiter="__",
        env_nested_max_split=1,               # 关键：防止 LLM__API_KEY 被拆成 llm.api.key
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",                       # 忽略 .env 中属于其他组件的 key
    )

    environment: Literal["dev", "staging", "prod"] = "dev"
    llm: LLMConfig = Field(default_factory=LLMConfig)
    session: SessionConfig = Field(default_factory=SessionConfig)
    tables: TablesConfig = Field(default_factory=TablesConfig)
    s3: S3Config | None = None
    agent: AgentConfig = Field(default_factory=AgentConfig)
    prompts: PromptsConfig = Field(default_factory=PromptsConfig)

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
            init_settings,                       # 最高优先级：Settings(app_name=...)
            env_settings,                        # 系统环境变量
            dotenv_settings,                     # .env
            YamlConfigSettingsSource(settings_cls),  # YAML
            file_secret_settings,                # secrets 目录
        )
