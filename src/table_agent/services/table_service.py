"""表格生命周期管理：解析上传文件并以 Parquet 持久化。"""

import asyncio
import json
import os
import re
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

import duckdb
import pandas as pd

from table_agent.core.config import S3Config, TablesConfig
from table_agent.core.exceptions import (
    TableLoadError,
    TableNotFoundError,
    TableUnsupportedTypeError,
    TableUploadTooLargeError,
    ToolExecutionError,
)
from table_agent.core.logging import get_logger
from table_agent.models.table import TableSchema
from table_agent.parsers.csv import parse_csv
from table_agent.parsers.excel import parse_excel_sheets
from table_agent.parsers.normalizer import normalize
from table_agent.parsers.schema_infer import infer_schema
from table_agent.services.s3_service import S3Service

logger = get_logger(__name__)

_MUTATION_TYPES = {"INSERT", "UPDATE", "DELETE"}
_TABLE_ID_PATTERN = re.compile(r"^tbl_[0-9a-f]{8}$")


def _new_table_id() -> str:
    """生成合法 SQL 标识符格式的 table_id（tbl_ + 8 位 hex）。"""
    return f"tbl_{uuid.uuid4().hex[:8]}"


def _read_parquet(path: Path) -> pd.DataFrame:
    con = duckdb.connect(":memory:")
    try:
        return con.execute(
            "SELECT * FROM read_parquet(?)", [str(path)]
        ).df()
    finally:
        con.close()


def _write_parquet(df: pd.DataFrame, path: Path) -> None:
    con = duckdb.connect(":memory:")
    try:
        con.register("table_data", df)
        con.execute(
            "COPY table_data TO ? (FORMAT PARQUET)", [str(path)]
        )
    finally:
        con.close()


def _execute_mutation(
    table_id: str, sql: str, df: pd.DataFrame
) -> pd.DataFrame:
    con = duckdb.connect(
        ":memory:", config={"enable_external_access": "false"}
    )
    try:
        mutation_df = df.copy()
        for column in mutation_df.columns:
            values = mutation_df[column]
            if pd.api.types.is_object_dtype(values.dtype) and values.isna().all():
                mutation_df[column] = values.astype("string")
        con.register("incoming_data", mutation_df)
        con.execute(
            f'CREATE TABLE "{table_id}" AS SELECT * FROM incoming_data'
        )
        con.execute(sql)
        return con.execute(f'SELECT * FROM "{table_id}"').df()
    except duckdb.Error as exc:
        raise ToolExecutionError(
            f"SQL 执行失败: {exc}", code="sql_execution_failed"
        ) from exc
    finally:
        con.close()


class TableService:
    """管理 table_id、schema 与落盘 Parquet 文件。"""

    supports_ping = False

    def __init__(
        self, config: TablesConfig, *, s3_config: S3Config | None = None
    ) -> None:
        self._config = config
        self._s3 = S3Service.from_config(s3_config) if s3_config else None
        self._staging: tempfile.TemporaryDirectory[str] | None = None
        self._paths: dict[str, Path] = {}
        self._sheet_paths: dict[str, dict[str, Path]] = {}
        self._table_dirs: dict[str, Path] = {}
        self._schemas: dict[str, TableSchema] = {}
        self._sheet_schemas: dict[str, dict[str, TableSchema]] = {}
        self._sheet_names: dict[str, list[str]] = {}
        self._filenames: dict[str, str] = {}
        self._export_filenames: dict[str, str] = {}
        self._table_sessions: dict[str, str | None] = {}
        self._versions: dict[str, int] = {}
        self._version_sheets: dict[str, dict[int, list[str]]] = {}
        self._session_tables: dict[str, set[str]] = {}
        self._lock = asyncio.Lock()

    async def startup(self) -> None:
        if self._s3 is None:
            self._config.storage_dir.mkdir(parents=True, exist_ok=True)
            records = await asyncio.to_thread(self._load_persisted_tables)
        else:
            self._staging = tempfile.TemporaryDirectory(
                prefix="table-agent-s3-"
            )
            try:
                records = await asyncio.to_thread(self._load_s3_tables)
            except Exception:
                self._staging.cleanup()
                self._staging = None
                raise
        self._paths = {
            table_id: record["path"] for table_id, record in records.items()
        }
        self._sheet_paths = {
            table_id: record["sheet_paths"]
            for table_id, record in records.items()
        }
        self._table_dirs = {
            table_id: record["table_dir"]
            for table_id, record in records.items()
        }
        self._schemas = {
            table_id: record["schema"] for table_id, record in records.items()
        }
        self._sheet_schemas = {
            table_id: record["sheet_schemas"]
            for table_id, record in records.items()
        }
        self._sheet_names = {
            table_id: record["sheet_names"]
            for table_id, record in records.items()
        }
        self._filenames = {
            table_id: record["filename"] for table_id, record in records.items()
        }
        self._export_filenames = {
            table_id: record["export_filename"]
            for table_id, record in records.items()
        }
        self._table_sessions = {
            table_id: record["session_id"] for table_id, record in records.items()
        }
        self._versions = {
            table_id: record["version"] for table_id, record in records.items()
        }
        self._version_sheets = {
            table_id: record["version_sheets"]
            for table_id, record in records.items()
        }
        self._session_tables = {}
        for table_id, record in records.items():
            for session_id in record["session_ids"]:
                self._session_tables.setdefault(session_id, set()).add(table_id)
        logger.info(
            "table service ready: backend=%s tables=%d",
            "s3" if self._s3 else "local",
            len(self._paths),
        )

    async def aclose(self) -> None:
        self._paths.clear()
        self._sheet_paths.clear()
        self._table_dirs.clear()
        self._schemas.clear()
        self._sheet_schemas.clear()
        self._sheet_names.clear()
        self._filenames.clear()
        self._export_filenames.clear()
        self._table_sessions.clear()
        self._versions.clear()
        self._version_sheets.clear()
        self._session_tables.clear()
        if self._staging is not None:
            self._staging.cleanup()
            self._staging = None

    async def ingest_file(
        self,
        path: str | Path,
        *,
        session_id: str | None = None,
        filename: str | None = None,
    ) -> str:
        """解析上传文件并持久化为 Parquet，返回 table_id。"""
        path = Path(path)
        ext = path.suffix.lower()
        if ext not in self._config.allowed_extensions:
            raise TableUnsupportedTypeError(
                f"不支持的扩展名: {ext}，允许: {self._config.allowed_extensions}"
            )
        size_mb = path.stat().st_size / (1024 * 1024)
        if size_mb > self._config.max_file_size_mb:
            raise TableUploadTooLargeError(
                f"文件过大: {size_mb:.1f}MB > {self._config.max_file_size_mb}MB"
            )

        if ext == ".csv":
            parsed_sheets = {"Sheet1": await asyncio.to_thread(parse_csv, path)}
        elif ext == ".xlsx":
            parsed_sheets = await asyncio.to_thread(parse_excel_sheets, path)
        else:
            raise TableLoadError(f"没有可用解析器: {ext}")

        normalized_sheets = {
            sheet_name: normalize(df)
            for sheet_name, df in parsed_sheets.items()
            if len(df.columns) > 0
        }
        if not normalized_sheets:
            raise TableLoadError(
                "Excel 中没有包含列的工作表", code="table_empty"
            )
        for sheet_name, df in normalized_sheets.items():
            if df.empty:
                raise TableLoadError(
                    f"工作表为空（无数据行）: {sheet_name}",
                    code="table_empty",
                )
        table_id = _new_table_id()
        stored_filename = self._safe_filename(filename or path.name)
        export_filename = (
            stored_filename
            if stored_filename.lower().endswith(".xlsx")
            else f"{Path(stored_filename).stem}.xlsx"
        )
        if self._s3 is not None and session_id is None:
            raise TableLoadError(
                "S3 上传必须提供 session_id",
                code="table_session_required",
            )
        table_dir = self._table_dir(table_id, session_id)
        sheet_names = list(normalized_sheets)
        sheet_paths = {
            sheet_name: self._version_path(
                table_dir, 1, stored_filename, sheet_name, sheet_names
            )
            for sheet_name in sheet_names
        }
        current_path = sheet_paths[sheet_names[0]]
        session_ids = [session_id] if session_id else []

        try:
            table_dir.mkdir(parents=True, exist_ok=False)
            original_dir = table_dir / "original"
            original_dir.mkdir()
            await asyncio.to_thread(
                shutil.copy2, path, original_dir / stored_filename
            )
            for sheet_name, df in normalized_sheets.items():
                sheet_paths[sheet_name].parent.mkdir(
                    parents=True, exist_ok=True
                )
                await asyncio.to_thread(
                    _write_parquet, df, sheet_paths[sheet_name]
                )
            export_path = self._export_path(
                table_dir, 1, export_filename
            )
            await asyncio.to_thread(
                self._write_xlsx, normalized_sheets, export_path
            )
            await asyncio.to_thread(
                self._write_manifest,
                table_dir,
                table_id,
                session_id,
                stored_filename,
                session_ids,
                1,
                sheet_names,
                export_filename,
                {1: sheet_names},
            )
            if self._s3 is not None:
                await asyncio.to_thread(
                    self._upload_table_files,
                    table_id,
                    session_id,
                    table_dir,
                )
        except Exception:
            if table_dir.exists():
                await asyncio.to_thread(shutil.rmtree, table_dir)
            if self._s3 is not None:
                try:
                    await asyncio.to_thread(
                        self._s3.delete_prefix,
                        self._s3_prefix(session_id, table_id),
                    )
                except Exception:
                    logger.exception(
                        "failed cleaning up incomplete S3 table %s", table_id
                    )
            raise

        sheet_schemas = {
            sheet_name: infer_schema(df, table_id=table_id)
            for sheet_name, df in normalized_sheets.items()
        }
        async with self._lock:
            self._paths[table_id] = current_path
            self._sheet_paths[table_id] = sheet_paths
            self._table_dirs[table_id] = table_dir
            self._schemas[table_id] = sheet_schemas[sheet_names[0]]
            self._sheet_schemas[table_id] = sheet_schemas
            self._sheet_names[table_id] = sheet_names
            self._filenames[table_id] = stored_filename
            self._export_filenames[table_id] = export_filename
            self._table_sessions[table_id] = session_id
            self._versions[table_id] = 1
            self._version_sheets[table_id] = {1: sheet_names}
            if session_id:
                self._session_tables.setdefault(session_id, set()).add(table_id)

        logger.info(
            "ingested %s: %d rows x %d columns (session=%s)",
            table_id,
            sum(len(df) for df in normalized_sheets.values()),
            len(normalized_sheets[sheet_names[0]].columns),
            session_id,
        )
        return table_id

    async def get_dataframe(
        self,
        table_id: str,
        sheet_name: str | None = None,
        *,
        session_id: str | None = None,
    ) -> pd.DataFrame:
        """通过 DuckDB 从当前 Parquet 文件读取工作表。"""
        async with self._lock:
            self._ensure_table_exists(table_id, session_id)
            sheet_name = self._resolve_sheet(table_id, sheet_name)
            path = self._sheet_paths[table_id][sheet_name]
            return await asyncio.to_thread(_read_parquet, path)

    async def get_schema(
        self,
        table_id: str,
        sheet_name: str | None = None,
        *,
        session_id: str | None = None,
    ) -> TableSchema:
        async with self._lock:
            self._ensure_table_exists(table_id, session_id)
            sheet_name = self._resolve_sheet(table_id, sheet_name)
            return self._sheet_schemas[table_id][sheet_name]

    async def get_sheets(
        self, table_id: str, *, session_id: str | None = None
    ) -> list[str]:
        async with self._lock:
            self._ensure_table_exists(table_id, session_id)
            return list(self._sheet_names[table_id])

    async def update_sql(
        self,
        table_id: str,
        sql: str,
        sheet_name: str | None = None,
        *,
        session_id: str | None = None,
    ) -> tuple[int, TableSchema]:
        """在工作表上执行单条 DML，并保存完整工作簿的新版本。"""
        self._validate_mutation(sql)
        async with self._lock:
            self._ensure_table_exists(table_id, session_id)
            sheet_name = self._resolve_sheet(table_id, sheet_name)
            old_version = self._versions[table_id]
            new_version = old_version + 1
            sheets = {
                name: await asyncio.to_thread(_read_parquet, path)
                for name, path in self._sheet_paths[table_id].items()
            }
            updated_df = await asyncio.to_thread(
                _execute_mutation, table_id, sql, sheets[sheet_name]
            )
            sheets[sheet_name] = updated_df
            return await self._commit_sheet_changes(
                table_id, sheets, self._sheet_names[table_id], new_version
            )

    async def create_sheet(
        self,
        table_id: str,
        sheet_name: str,
        columns: list[str],
        *,
        session_id: str | None = None,
    ) -> tuple[int, TableSchema]:
        if not columns or any(not column.strip() for column in columns):
            raise TableLoadError(
                "新工作表必须至少有一个非空列名",
                code="sheet_columns_required",
            )
        if len({column.casefold() for column in columns}) != len(columns):
            raise TableLoadError(
                "工作表列名不能重复", code="sheet_duplicate_columns"
            )
        async with self._lock:
            self._ensure_table_exists(table_id, session_id)
            self._validate_new_sheet_name(table_id, sheet_name)
            sheets = await self._read_all_sheets(table_id)
            sheets[sheet_name] = pd.DataFrame(
                {
                    column: pd.Series(dtype="string")
                    for column in columns
                }
            )
            names = [*self._sheet_names[table_id], sheet_name]
            return await self._commit_sheet_changes(
                table_id, sheets, names, self._versions[table_id] + 1
            )

    async def delete_sheet(
        self,
        table_id: str,
        sheet_name: str,
        *,
        session_id: str | None = None,
    ) -> int:
        async with self._lock:
            self._ensure_table_exists(table_id, session_id)
            sheet_name = self._resolve_sheet(table_id, sheet_name)
            if len(self._sheet_names[table_id]) == 1:
                raise TableLoadError(
                    "不能删除工作簿中的最后一个工作表",
                    code="sheet_last_delete",
                )
            sheets = await self._read_all_sheets(table_id)
            del sheets[sheet_name]
            names = [
                name for name in self._sheet_names[table_id]
                if name != sheet_name
            ]
            version, _ = await self._commit_sheet_changes(
                table_id, sheets, names, self._versions[table_id] + 1
            )
            return version

    async def export_workbook(
        self, table_id: str, *, session_id: str | None = None
    ) -> tuple[str, bytes]:
        async with self._lock:
            self._ensure_table_exists(table_id, session_id)
            path = self._export_path(
                self._table_dirs[table_id],
                self._versions[table_id],
                self._export_filenames[table_id],
            )
            content = await asyncio.to_thread(path.read_bytes)
            return self._export_filenames[table_id], content

    async def _read_all_sheets(
        self, table_id: str
    ) -> dict[str, pd.DataFrame]:
        return {
            name: await asyncio.to_thread(_read_parquet, path)
            for name, path in self._sheet_paths[table_id].items()
        }

    def _ensure_table_exists(
        self, table_id: str, session_id: str | None = None
    ) -> None:
        if (
            table_id not in self._sheet_paths
            or (
                session_id is not None
                and self._table_sessions.get(table_id) != session_id
            )
        ):
            raise TableNotFoundError(f"表格不存在: {table_id}")

    def _resolve_sheet(
        self, table_id: str, sheet_name: str | None
    ) -> str:
        names = self._sheet_names[table_id]
        resolved = sheet_name or names[0]
        if resolved not in names:
            raise TableLoadError(
                f"工作表不存在: {resolved}",
                code="sheet_not_found",
            )
        return resolved

    def _validate_new_sheet_name(self, table_id: str, sheet_name: str) -> None:
        if (
            not sheet_name
            or len(sheet_name) > 31
            or any(character in sheet_name for character in "[]:*?/\\")
            or sheet_name.startswith("'")
            or sheet_name.endswith("'")
        ):
            raise TableLoadError(
                "工作表名称无效（最多 31 个字符，且不能包含 []:*?/\\ 或首尾单引号）",
                code="sheet_name_invalid",
            )
        if any(
            existing.casefold() == sheet_name.casefold()
            for existing in self._sheet_names[table_id]
        ):
            raise TableLoadError(
                f"工作表已存在: {sheet_name}",
                code="sheet_already_exists",
            )

    async def _commit_sheet_changes(
        self,
        table_id: str,
        sheets: dict[str, pd.DataFrame],
        sheet_names: list[str],
        version: int,
    ) -> tuple[int, TableSchema]:
        if not sheet_names or set(sheets) != set(sheet_names):
            raise TableLoadError(
                "工作表列表与数据不匹配", code="sheet_state_invalid"
            )
        session_ids = sorted(
            session_id
            for session_id, table_ids in self._session_tables.items()
            if table_id in table_ids
        )
        commit_args = (
            self._table_dirs[table_id],
            table_id,
            self._table_sessions[table_id],
            self._filenames[table_id],
            self._export_filenames[table_id],
            session_ids,
            version,
            sheets,
            sheet_names,
            {
                **self._version_sheets[table_id],
                version: list(sheet_names),
            },
        )
        if self._s3 is None:
            sheet_paths = await asyncio.to_thread(
                self._commit_update, *commit_args
            )
        else:
            sheet_paths = await asyncio.to_thread(
                self._commit_s3_update, *commit_args
            )
        sheet_schemas = {
            name: infer_schema(df, table_id=table_id)
            for name, df in sheets.items()
        }
        self._sheet_paths[table_id] = sheet_paths
        self._sheet_schemas[table_id] = sheet_schemas
        self._sheet_names[table_id] = list(sheet_names)
        self._paths[table_id] = sheet_paths[sheet_names[0]]
        self._schemas[table_id] = sheet_schemas[sheet_names[0]]
        self._versions[table_id] = version
        self._version_sheets[table_id] = {
            **self._version_sheets[table_id],
            version: list(sheet_names),
        }
        logger.info(
            "updated workbook %s: version=%d sheets=%d",
            table_id,
            version,
            len(sheet_names),
        )
        return version, sheet_schemas[sheet_names[0]]

    async def list_versions(
        self, table_id: str, *, session_id: str | None = None
    ) -> tuple[int, list[int]]:
        async with self._lock:
            self._ensure_table_exists(table_id, session_id)
            current_version = self._versions.get(table_id)
            if current_version is None:
                raise TableNotFoundError(f"表格不存在: {table_id}")
            return current_version, list(range(1, current_version))

    async def list_tables(self, session_id: str | None = None) -> list[str]:
        async with self._lock:
            if session_id is None:
                return sorted(self._paths)
            return sorted(self._session_tables.get(session_id, set()))

    async def delete_table(
        self, table_id: str, *, session_id: str | None = None
    ) -> None:
        async with self._lock:
            self._ensure_table_exists(table_id, session_id)
            table_dir = self._table_dirs[table_id]
            if self._s3 is not None:
                await asyncio.to_thread(
                    self._s3.delete_prefix,
                    self._s3_prefix(
                        self._table_sessions[table_id], table_id
                    ),
                )
                await asyncio.to_thread(shutil.rmtree, table_dir)
            else:
                await asyncio.to_thread(shutil.rmtree, table_dir)
            self._paths.pop(table_id)
            self._sheet_paths.pop(table_id)
            self._table_dirs.pop(table_id)
            self._schemas.pop(table_id)
            self._sheet_schemas.pop(table_id)
            self._sheet_names.pop(table_id)
            self._filenames.pop(table_id)
            self._export_filenames.pop(table_id)
            self._table_sessions.pop(table_id)
            self._versions.pop(table_id)
            self._version_sheets.pop(table_id)
            for tables in self._session_tables.values():
                tables.discard(table_id)

    async def release_session(self, session_id: str) -> None:
        """会话删除时级联释放其关联表格。"""
        table_ids = await self.list_tables(session_id=session_id)
        for table_id in table_ids:
            await self.delete_table(table_id, session_id=session_id)
        async with self._lock:
            self._session_tables.pop(session_id, None)
        if table_ids:
            logger.info("released %d tables for session %s", len(table_ids), session_id)

    @staticmethod
    def _validate_mutation(sql: str) -> None:
        try:
            statements = duckdb.extract_statements(sql)
        except duckdb.Error as exc:
            raise ToolExecutionError(
                f"SQL 解析失败: {exc}", code="sql_invalid"
            ) from exc
        if len(statements) != 1:
            raise ToolExecutionError(
                "仅允许执行一条 SQL 语句", code="sql_multiple_statements"
            )
        statement_type = statements[0].type.name
        if statement_type not in _MUTATION_TYPES:
            raise ToolExecutionError(
                "仅允许 INSERT、UPDATE 或 DELETE", code="sql_not_mutation"
            )

    @staticmethod
    def _write_manifest(
        table_dir: Path,
        table_id: str,
        session_id: str | None,
        filename: str,
        session_ids: list[str],
        version: int,
        sheet_names: list[str],
        export_filename: str,
        version_sheets: dict[int, list[str]],
    ) -> None:
        manifest_path = table_dir / "metadata.json"
        temporary_path = table_dir / f".metadata-{uuid.uuid4().hex}.tmp"
        metadata = {
            "table_id": table_id,
            "session_id": session_id,
            "filename": filename,
            "session_ids": session_ids,
            "current_version": version,
            "sheet_names": sheet_names,
            "export_filename": export_filename,
            "version_sheets": version_sheets,
        }
        try:
            temporary_path.write_text(
                json.dumps(metadata, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(temporary_path, manifest_path)
        finally:
            temporary_path.unlink(missing_ok=True)

    @classmethod
    def _commit_update(
        cls,
        table_dir: Path,
        table_id: str,
        session_id: str | None,
        filename: str,
        export_filename: str,
        session_ids: list[str],
        version: int,
        sheets: dict[str, pd.DataFrame],
        sheet_names: list[str],
        version_sheets: dict[int, list[str]],
    ) -> dict[str, Path]:
        version_dir = table_dir / "versions" / f"{version:08d}"
        version_dir.mkdir(parents=True, exist_ok=False)
        try:
            paths = {
                name: cls._version_path(
                    table_dir, version, filename, name, sheet_names
                )
                for name in sheet_names
            }
            for name, df in sheets.items():
                _write_parquet(df, paths[name])
            cls._write_xlsx(
                sheets,
                cls._export_path(table_dir, version, export_filename),
            )
            cls._write_manifest(
                table_dir,
                table_id,
                session_id,
                filename,
                session_ids,
                version,
                sheet_names,
                export_filename,
                version_sheets,
            )
            return paths
        except Exception:
            shutil.rmtree(version_dir, ignore_errors=True)
            raise

    def _load_persisted_tables(self) -> dict[str, dict[str, Any]]:
        records: dict[str, dict[str, Any]] = {}
        for manifest_path in sorted(self._config.storage_dir.glob("**/metadata.json")):
            table_dir = manifest_path.parent
            metadata = self._read_manifest(manifest_path)
            table_id = metadata["table_id"]
            filename = metadata["filename"]
            session_id = metadata["session_id"]
            session_ids = metadata["session_ids"]
            version = metadata["current_version"]
            sheet_names = metadata["sheet_names"]
            export_filename = metadata["export_filename"]
            version_sheets = metadata["version_sheets"]
            if table_id in records or table_dir.name != table_id:
                raise TableLoadError(
                    f"表格元数据重复或目录格式错误: {manifest_path}",
                    code="table_metadata_invalid",
                )
            sheet_paths = {
                name: self._version_path(
                    table_dir, version, filename, name, sheet_names
                )
                for name in sheet_names
            }
            legacy_current_path = table_dir / "current.parquet"
            first_path = sheet_paths[sheet_names[0]]
            if not first_path.is_file() and legacy_current_path.is_file():
                first_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(legacy_current_path, first_path)
            for name, current_path in sheet_paths.items():
                if not current_path.is_file():
                    raise TableLoadError(
                        f"当前 Parquet 文件不存在: {current_path}",
                        code="table_parquet_missing",
                    )
            for old_version in range(1, version):
                old_sheet_names = version_sheets[old_version]
                for name in old_sheet_names:
                    archived_path = self._version_path(
                        table_dir,
                        old_version,
                        filename,
                        name,
                        old_sheet_names,
                    )
                    legacy_archived_path = (
                        table_dir / "versions" / f"{old_version:08d}.parquet"
                    )
                    if (
                        not archived_path.is_file()
                        and len(old_sheet_names) == 1
                        and legacy_archived_path.is_file()
                    ):
                        archived_path.parent.mkdir(
                            parents=True, exist_ok=True
                        )
                        shutil.copy2(legacy_archived_path, archived_path)
                    if not archived_path.is_file():
                        raise TableLoadError(
                            f"历史 Parquet 文件不存在: {archived_path}",
                            code="table_version_missing",
                        )
            sheet_data = {
                name: _read_parquet(path)
                for name, path in sheet_paths.items()
            }
            sheet_schemas = {
                name: infer_schema(df, table_id=table_id)
                for name, df in sheet_data.items()
            }
            export_path = self._export_path(
                table_dir, version, export_filename
            )
            if not export_path.is_file():
                self._write_xlsx(sheet_data, export_path)
            records[table_id] = {
                "path": first_path,
                "sheet_paths": sheet_paths,
                "schema": sheet_schemas[sheet_names[0]],
                "sheet_schemas": sheet_schemas,
                "sheet_names": sheet_names,
                "filename": filename,
                "export_filename": export_filename,
                "version": version,
                "version_sheets": version_sheets,
                "session_ids": session_ids,
                "session_id": session_id,
                "table_dir": table_dir,
            }
        return records

    def _table_dir(self, table_id: str, session_id: str | None) -> Path:
        session_folder = self._session_folder(session_id)
        if self._s3 is None:
            return self._config.storage_dir / session_folder / table_id
        if self._staging is None:
            raise RuntimeError("S3 staging directory has not been initialized")
        return Path(self._staging.name) / session_folder / table_id

    @staticmethod
    def _session_folder(session_id: str | None) -> str:
        return quote(session_id or "_unassigned", safe="-_.~")

    @staticmethod
    def _safe_filename(filename: str) -> str:
        safe_name = Path(filename.replace("\\", "/")).name
        if safe_name in {"", ".", ".."}:
            return "upload"
        return safe_name

    @staticmethod
    def _version_path(
        table_dir: Path,
        version: int,
        filename: str,
        sheet_name: str | None = None,
        sheet_names: list[str] | None = None,
    ) -> Path:
        if sheet_name is None or len(sheet_names or []) == 1:
            parquet_filename = f"{Path(filename).stem}.parquet"
        else:
            parquet_filename = f"{quote(sheet_name, safe='-_.~')}.parquet"
        return (
            table_dir
            / "versions"
            / f"{version:08d}"
            / parquet_filename
        )

    @staticmethod
    def _export_path(
        table_dir: Path, version: int, export_filename: str
    ) -> Path:
        return (
            table_dir
            / "versions"
            / f"{version:08d}"
            / export_filename
        )

    @staticmethod
    def _write_xlsx(
        sheets: dict[str, pd.DataFrame], path: Path
    ) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with pd.ExcelWriter(path, engine="openpyxl") as writer:
            for name, df in sheets.items():
                df.to_excel(writer, sheet_name=name, index=False)

    @classmethod
    def _s3_prefix(cls, session_id: str | None, table_id: str) -> str:
        return f"{cls._session_folder(session_id)}/{table_id}/"

    def _upload_table_files(
        self, table_id: str, session_id: str | None, table_dir: Path
    ) -> None:
        if self._s3 is None:
            raise RuntimeError("S3 storage is not configured")
        for file_path in sorted(path for path in table_dir.rglob("*") if path.is_file()):
            relative_path = file_path.relative_to(table_dir).as_posix()
            self._s3.upload_file(
                file_path,
                self._s3_key(session_id, table_id, relative_path),
            )

    def _load_s3_tables(self) -> dict[str, dict[str, Any]]:
        if self._s3 is None or self._staging is None:
            raise RuntimeError("S3 storage is not initialized")
        object_keys = set(self._s3.list_objects())
        manifest_pattern = re.compile(
            r"^([^/]+)/(tbl_[0-9a-f]{8})/metadata\.json$"
        )
        records: dict[str, dict[str, Any]] = {}
        for key in sorted(object_keys):
            match = manifest_pattern.fullmatch(key)
            if match is None:
                continue
            session_folder, table_id = match.groups()
            if table_id in records:
                raise TableLoadError(
                    f"S3 表格元数据重复: {table_id}",
                    code="table_metadata_invalid",
                )
            manifest_path = self._table_dir(
                table_id, self._decode_session_folder(session_folder)
            ) / "metadata.json"
            self._s3.download_file(key, manifest_path)
            metadata = self._read_manifest(manifest_path, table_id)
            session_id = metadata["session_id"]
            expected_folder = self._session_folder(session_id)
            if session_folder != expected_folder:
                raise TableLoadError(
                    f"S3 会话目录与元数据不一致: {key}",
                    code="table_metadata_invalid",
                )
            table_dir = self._table_dir(table_id, session_id)
            table_dir.mkdir(parents=True, exist_ok=True)
            current_version = metadata["current_version"]
            sheet_names = metadata["sheet_names"]
            filename = metadata["filename"]
            export_filename = metadata["export_filename"]
            version_sheets = metadata["version_sheets"]
            sheet_paths = {
                name: self._version_path(
                    table_dir,
                    current_version,
                    filename,
                    name,
                    sheet_names,
                )
                for name in sheet_names
            }
            original_path = table_dir / "original" / metadata["filename"]
            original_key = self._s3_key(
                session_id,
                table_id,
                f"original/{metadata['filename']}",
            )
            if original_key not in object_keys:
                raise TableLoadError(
                    f"S3 原始文件对象不存在: {original_key}",
                    code="table_original_file_missing",
                )
            self._s3.download_file(original_key, original_path)
            for version in range(1, current_version + 1):
                version_sheet_names = version_sheets[version]
                for name in version_sheet_names:
                    version_path = self._version_path(
                        table_dir,
                        version,
                        filename,
                        name,
                        version_sheet_names,
                    )
                    version_key = self._s3_key(
                        session_id,
                        table_id,
                        version_path.relative_to(table_dir).as_posix(),
                    )
                    if version_key not in object_keys:
                        raise TableLoadError(
                            f"S3 Parquet 版本对象不存在: {version_key}",
                            code="table_version_missing",
                        )
            for name, current_path in sheet_paths.items():
                self._s3.download_file(
                    self._s3_key(
                        session_id,
                        table_id,
                        current_path.relative_to(table_dir).as_posix(),
                    ),
                    current_path,
                )
            export_path = self._export_path(
                table_dir, current_version, export_filename
            )
            export_key = self._s3_key(
                session_id,
                table_id,
                export_path.relative_to(table_dir).as_posix(),
            )
            if export_key in object_keys:
                self._s3.download_file(export_key, export_path)
            else:
                self._write_xlsx(
                    {
                        name: _read_parquet(path)
                        for name, path in sheet_paths.items()
                    },
                    export_path,
                )
            sheet_schemas = {
                name: infer_schema(_read_parquet(path), table_id=table_id)
                for name, path in sheet_paths.items()
            }
            records[table_id] = {
                "path": sheet_paths[sheet_names[0]],
                "sheet_paths": sheet_paths,
                "schema": sheet_schemas[sheet_names[0]],
                "sheet_schemas": sheet_schemas,
                "sheet_names": sheet_names,
                "filename": filename,
                "export_filename": export_filename,
                "version": metadata["current_version"],
                "version_sheets": version_sheets,
                "session_ids": metadata["session_ids"],
                "session_id": session_id,
                "table_dir": table_dir,
            }
        return records

    @staticmethod
    def _decode_session_folder(session_folder: str) -> str | None:
        value = unquote(session_folder)
        return None if value == "_unassigned" else value

    @classmethod
    def _s3_key(
        cls, session_id: str | None, table_id: str, name: str
    ) -> str:
        return f"{cls._s3_prefix(session_id, table_id)}{name}"

    def _commit_s3_update(
        self,
        table_dir: Path,
        table_id: str,
        session_id: str | None,
        filename: str,
        export_filename: str,
        session_ids: list[str],
        version: int,
        sheets: dict[str, pd.DataFrame],
        sheet_names: list[str],
        version_sheets: dict[int, list[str]],
    ) -> dict[str, Path]:
        if self._s3 is None:
            raise RuntimeError("S3 storage is not configured")

        version_dir = table_dir / "versions" / f"{version:08d}"
        version_dir.mkdir(parents=True, exist_ok=False)
        sheet_paths = {
            name: self._version_path(
                table_dir, version, filename, name, sheet_names
            )
            for name in sheet_names
        }
        export_path = self._export_path(
            table_dir, version, export_filename
        )
        staged_manifest = table_dir / f".metadata-{uuid.uuid4().hex}.json"
        version_prefix = (
            f"{self._s3_prefix(session_id, table_id)}"
            f"versions/{version:08d}/"
        )
        manifest = {
            "table_id": table_id,
            "session_id": session_id,
            "filename": filename,
            "session_ids": session_ids,
            "current_version": version,
            "sheet_names": sheet_names,
            "export_filename": export_filename,
            "version_sheets": version_sheets,
        }
        manifest_uploaded = False
        try:
            for name, df in sheets.items():
                _write_parquet(df, sheet_paths[name])
            self._write_xlsx(sheets, export_path)
            staged_manifest.write_text(
                json.dumps(manifest, ensure_ascii=False),
                encoding="utf-8",
            )
            for file_path in sorted(
                path for path in version_dir.rglob("*") if path.is_file()
            ):
                relative_path = file_path.relative_to(table_dir).as_posix()
                self._s3.upload_file(
                    file_path,
                    self._s3_key(session_id, table_id, relative_path),
                )
            self._s3.upload_file(
                staged_manifest,
                self._s3_key(session_id, table_id, "metadata.json"),
            )
            manifest_uploaded = True
            os.replace(staged_manifest, table_dir / "metadata.json")
            return sheet_paths
        except Exception:
            if not manifest_uploaded:
                try:
                    self._s3.delete_prefix(version_prefix)
                except Exception:
                    logger.exception(
                        "failed cleaning up incomplete S3 version %d for table %s",
                        version,
                        table_id,
                    )
                shutil.rmtree(version_dir, ignore_errors=True)
            raise
        finally:
            staged_manifest.unlink(missing_ok=True)

    @staticmethod
    def _read_manifest(
        path: Path, expected_table_id: str | None = None
    ) -> dict[str, Any]:
        try:
            metadata = json.loads(path.read_text(encoding="utf-8"))
            table_id = metadata["table_id"]
            filename = metadata["filename"]
            session_ids = metadata["session_ids"]
            version = metadata["current_version"]
        except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
            raise TableLoadError(
                f"表格元数据损坏: {path}: {exc}",
                code="table_metadata_invalid",
            ) from exc
        session_id = metadata.get("session_id")
        if (
            session_id is None
            and isinstance(session_ids, list)
            and len(session_ids) == 1
        ):
            session_id = session_ids[0]
        metadata["session_id"] = session_id
        sheet_names = metadata.get("sheet_names", ["Sheet1"])
        export_filename = metadata.get("export_filename")
        if export_filename is None and isinstance(filename, str):
            export_filename = (
                filename
                if filename.lower().endswith(".xlsx")
                else f"{Path(filename).stem}.xlsx"
            )
        metadata["sheet_names"] = sheet_names
        metadata["export_filename"] = export_filename
        version_sheets = metadata.get("version_sheets")
        if version_sheets is None:
            version_sheets = (
                {
                    str(item): sheet_names
                    for item in range(1, version + 1)
                }
                if isinstance(version, int)
                and not isinstance(version, bool)
                and version >= 1
                else {}
            )
        if isinstance(version_sheets, dict):
            try:
                normalized_version_sheets = {}
                for item, names in version_sheets.items():
                    if (
                        not isinstance(item, str)
                        or not item.isdigit()
                        or str(int(item)) != item
                    ):
                        raise ValueError("invalid workbook version key")
                    normalized_version_sheets[int(item)] = names
            except (TypeError, ValueError):
                normalized_version_sheets = {}
        else:
            normalized_version_sheets = {}
        metadata["version_sheets"] = normalized_version_sheets
        if (
            not isinstance(table_id, str)
            or not _TABLE_ID_PATTERN.fullmatch(table_id)
            or (expected_table_id is not None and table_id != expected_table_id)
            or not isinstance(filename, str)
            or TableService._safe_filename(filename) != filename
            or not isinstance(session_ids, list)
            or not all(isinstance(item, str) for item in session_ids)
            or (session_id is not None and not isinstance(session_id, str))
            or (session_id is not None and session_id not in session_ids)
            or not isinstance(sheet_names, list)
            or not sheet_names
            or not all(
                isinstance(name, str) and name for name in sheet_names
            )
            or len({name.casefold() for name in sheet_names})
            != len(sheet_names)
            or not isinstance(export_filename, str)
            or TableService._safe_filename(export_filename)
            != export_filename
            or not export_filename.lower().endswith(".xlsx")
            or not isinstance(version, int)
            or isinstance(version, bool)
            or version < 1
            or set(normalized_version_sheets) != set(range(1, version + 1))
            or any(
                not isinstance(names, list)
                or not names
                or not all(isinstance(name, str) and name for name in names)
                or len({name.casefold() for name in names}) != len(names)
                for names in normalized_version_sheets.values()
            )
            or normalized_version_sheets.get(version) != sheet_names
        ):
            raise TableLoadError(
                f"表格元数据格式错误: {path}",
                code="table_metadata_invalid",
            )
        return metadata
