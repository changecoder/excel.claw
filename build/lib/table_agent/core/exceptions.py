class TableAgentError(Exception):
    code: str = "internal_error"
    http_status: int = 500

    def __init__(self, message: str, *, code: str | None = None,
                 http_status: int | None = None, details: list[str] | None = None):
        super().__init__(message)
        if code:
            self.code = code
        if http_status:
            self.http_status = http_status
        self.details = details or []

class ConfigError(TableAgentError):
    """配置缺失、格式错误或校验失败。启动阶段抛出，映射为 500。"""
    code = "config_error"
    http_status = 500

class SessionNotFoundError(TableAgentError):
    """会话不存在。"""
    code = "session_not_found"
    http_status = 404

    def __init__(self, session_id: str) -> None:
        super().__init__(f"session not found: {session_id}")

class ToolExecutionError(TableAgentError):
    code = "tool_execution_error"
    http_status = 500

class TableLoadError(TableAgentError):
    code = "table_load_error"
    http_status = 400

class TableNotFoundError(TableAgentError):
    code = "table_not_found"
    http_status = 404

class TableUploadTooLargeError(TableAgentError):
    code = "table_file_too_large"
    http_status = 413

class TableUnsupportedTypeError(TableAgentError):
    code = "table_unsupported_extension"
    http_status = 415