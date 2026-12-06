"""普通 Python 工具目录：MCP 与内置助手共用函数、描述和参数定义。"""
import inspect
import threading
from pydantic import create_model, ConfigDict
from .tools import AITools

class ToolRegistry:
    def __init__(self, service):
        api = AITools(service)
        self.functions = {n: getattr(api, n) for n in dir(api)
                          if not n.startswith("_") and callable(getattr(api, n))}
        self.cancel = threading.local()

        def wait_proposal(id: str, timeout: float = 120) -> dict:
            """等待操作卡片终态（执行、失败、取消、过期），timeout 单位秒；超时返回当前状态，用于串起多步操作。"""
            return service.proposals.wait(id, timeout, getattr(self.cancel, "event", None))
        self.functions["wait_proposal"] = wait_proposal
        self.models = {}
        for name, fn in self.functions.items():
            fields = {n: (p.annotation, ... if p.default is inspect.Parameter.empty else p.default)
                      for n, p in inspect.signature(fn).parameters.items()}
            self.models[name] = create_model(name + "Parameters", __config__=ConfigDict(extra="forbid"), **fields)

    def definitions(self):
        return [{"type": "function", "function": {"name": n, "description": fn.__doc__ or "",
                "parameters": self.models[n].model_json_schema()}} for n, fn in self.functions.items()]

    def call(self, name, arguments, cancel=None):
        if name not in self.functions:
            raise ValueError("没有这个工具，请使用工具清单中的名称")
        args = dict(self.models[name].model_validate(arguments))
        if name == "wait_proposal":
            args["timeout"] = min(60, max(0, args["timeout"]))
        self.cancel.event = cancel
        try:
            return self.functions[name](**args)
        finally:
            self.cancel.event = None
