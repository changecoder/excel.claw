from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Column:
    name: str
    dtype: str
    nullable: bool
    sample: list[Any] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TableSchema:
    table_id: str
    columns: list[Column]
    row_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "table_id": self.table_id,
            "columns": [c.to_dict() for c in self.columns],
            "row_count": self.row_count,
        }

    def to_llm_text(self) -> str:
        """给 LLM 看的紧凑结构描述，避免完整 JSON 浪费 token。"""
        lines = [f"表 {self.table_id}（{self.row_count} 行）："]
        for c in self.columns:
            sample = ", ".join(repr(v) for v in c.sample[:3])
            null_mark = "，可空" if c.nullable else ""
            lines.append(f"  - {c.name}: {c.dtype}{null_mark}，样本: [{sample}]")
        return "\n".join(lines)