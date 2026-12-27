from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from table_agent.core.exceptions import ConfigError
from table_agent.core.logging import get_logger

logger = get_logger(__name__)

DEFAULT_PROMPTS_DIR = Path("configs/prompts")

@dataclass
class PromptTemplate:
    name: str
    version: int
    template: str
    description: str = ""

class PromptLoader:
    """按 name 加载 YAML 中的 template 字段。结果缓存，避免每次请求读盘。"""

    def __init__(self, prompts_dir: Path) -> None:
        self._dir = prompts_dir
        self._cache: dict[str, PromptTemplate] = {}

    @classmethod
    def from_config(cls, prompts_dir: str | Path | None = None) -> "PromptLoader":
        return cls(Path(prompts_dir) if prompts_dir else DEFAULT_PROMPTS_DIR)

    def get(self, name: str) -> str:
        """返回提示词文本。支持 `name@version` 形式指定版本（暂不实现多版本并存）。"""
        key = name.split("@", 1)[0]
        if key not in self._cache:
            self._cache[key] = self._load(key)
        return self._cache[key].template

    def get_meta(self, name: str) -> PromptTemplate:
        key = name.split("@", 1)[0]
        if key not in self._cache:
            self._cache[key] = self._load(key)
        return self._cache[key]

    def _load(self, name: str) -> PromptTemplate:
        path = self._dir / f"{name}.yaml"
        if not path.is_file():
            raise ConfigError(
                f"prompt template not found: {path}",
                code="prompt_template_not_found",
            )
        try:
            raw: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise ConfigError(
                f"invalid YAML in {path}: {exc}", code="prompt_yaml_invalid"
            ) from exc

        template = raw.get("template")
        if not isinstance(template, str) or not template.strip():
            raise ConfigError(
                f"prompt template missing 'template' field: {path}",
                code="prompt_template_empty",
            )
        return PromptTemplate(
            name=raw.get("name", name),
            version=int(raw.get("version", 1)),
            template=template,
            description=raw.get("description", ""),
        )