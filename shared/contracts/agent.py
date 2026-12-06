"""内置助手的非敏感配置和只读状态。"""
from typing import Literal
from .common import Contract


class AISettings(Contract):
    brain: Literal["deepseek", "relay"] = "relay"
    model: Literal["deepseek-flash", "deepseek-v4-pro"] = "deepseek-flash"
    base_url: str = "https://api.deepseek.com"


class BrainInfo(Contract):
    brain: Literal["deepseek", "relay"]
    model: str
    has_key: bool
    can_view_preview: bool = False
