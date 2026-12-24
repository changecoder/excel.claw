class ToolRegistry:
    """工具注册表。"""
    def __init__(self):
        self._tools = {}

    def register(self, name: str, tool):
        """注册工具。"""
        self._tools[name] = tool

    def get(self, name: str):
        """获取工具。"""
        return self._tools.get(name)