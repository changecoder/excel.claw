class ExcelAgentError(Exception):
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

class ConfigError(ExcelAgentError):
    """配置缺失、格式错误或校验失败。启动阶段抛出，映射为 500。"""
    code = "config_error"
    http_status = 500

class SessionNotFoundError(ExcelAgentError):
    """会话不存在。"""
    code = "session_not_found"
    http_status = 404