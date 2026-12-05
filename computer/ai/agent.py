"""DeepSeek 工具循环；网络只调用模型 API，绝不发送机械臂命令。"""
import json
import logging
import os
import queue
import threading
import time
from contextvars import copy_context
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from shared.contracts import AISettings, BrainInfo
from .conversation import relay_client, expected_turn

log = logging.getLogger("computer.ai")
SYSTEM = """移到节点/关键姿态/关节角用 propose_move，相机局部微调用 propose_camera_nudge，对准目标用 propose_aim；均需用户确认，不预计移动时间。
你是 reBot_cine 摄影机械臂的助手。回复简洁，不编造工具没有给出的数据，不清楚就问用户。
工具单位是米、弧度、秒；回复用户可以换成厘米和度。工程是单链，改动自动保存，用户可 Ctrl-Z 撤回整轮。
动机械臂只能用 propose_arm_action，绝不能绕过提案。enable、disable、gravity_comp_on、gravity_comp_off、
start、resume、calibrate_payload、ack_fault、move_to_keypose、move_to_joints、release_control、set_camera 需要用户确认，确认卡片会出现在对话框；其他提案由网页自动执行。
可用 wait_proposal 等结果，每次最多60秒。连不上主控板须如实告诉用户。不要把提案创建当作执行成功。
新建示例节点时先读取关节限位，若用户未指定姿态可选择限位内的示例角度，但必须说明是示例并做编排检查。
用户明确指定工程名时按指定名字创建。"""

class AgentError(Exception):
    pass

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise AgentError("AI 服务出错：不允许重定向")

def read_key(directory):
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if key:
        return key
    try:
        value = json.loads((directory / "ai_secrets.json").read_text()).get("deepseek_api_key", "")
        return value.strip() if isinstance(value, str) else ""
    except (OSError, ValueError, AttributeError):
        return ""

class Assistant:
    def __init__(self, directory, chat, registry):
        self.chat, self.registry = chat, registry
        self.key = read_key(directory)
        path = directory / "ai_settings.json"
        try:
            self.settings = AISettings.model_validate_json(path.read_text()) if path.exists() else AISettings(brain="deepseek" if self.key else "relay")
            parts = urlsplit(self.settings.base_url)
            if parts.scheme != "https" or not parts.netloc or parts.username or parts.password or parts.query or parts.fragment:
                raise ValueError()
        except Exception:
            raise ValueError("AI 配置不正确，请检查 ai_settings.json 的 brain、model 和 HTTPS base_url") from None
        if not self.key:
            self.settings.brain = "relay"
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(self.settings.model_dump_json(indent=2) + "\n")
        self.closed = threading.Event()
        self.lock = threading.Lock()
        self.running = set()
        chat.internal_brain = self.settings.brain == "deepseek"

    def info(self):
        return BrainInfo(brain=self.settings.brain, model=self.settings.model, has_key=bool(self.key))

    def start(self):
        if self.settings.brain == "deepseek":
            self.chat.interrupt_restart()

    def close(self):
        self.closed.set()

    def wake(self):
        if self.settings.brain != "deepseek":
            return
        with self.chat.condition:
            turn = self.chat._active()
            if not turn or turn.state != "waiting":
                return
            tid = turn.turn_id
        with self.lock:
            if tid in self.running:
                return
            self.running.add(tid)
        threading.Thread(target=self._run, args=(tid,), daemon=True, name="deepseek-turn").start()

    def _live(self, tid):
        with self.chat.condition:
            t = self.chat._active()
            return not self.closed.is_set() and not self.chat.closed and t is not None and t.turn_id == tid

    def _await(self, fn, tid, deadline, cancel, request_limit=None):
        request_deadline = time.monotonic() + request_limit if request_limit else None
        output = queue.Queue()
        context = copy_context()
        def worker():
            try:
                output.put((True, context.run(fn)))
            except Exception as exc:
                output.put((False, exc))
        threading.Thread(target=worker, daemon=True, name="deepseek-request").start()
        while self._live(tid):
            if time.monotonic() >= deadline:
                cancel.set()
                raise AgentError("AI 服务出错：本轮处理超过 5 分钟")
            if request_deadline is not None and time.monotonic() >= request_deadline:
                cancel.set()
                raise AgentError("AI 服务出错：请求超时")
            try:
                ok, value = output.get(timeout=.1)
            except queue.Empty:
                continue
            if not self._live(tid):
                break
            if ok:
                return value
            raise value
        cancel.set()
        return None

    def _request(self, messages, timeout):
        body = json.dumps({"model": self.settings.model, "messages": messages,
                           "tools": self.registry.definitions(), "stream": False}, ensure_ascii=False).encode()
        req = Request(self.settings.base_url.rstrip("/") + "/chat/completions", data=body,
                      headers={"Authorization": "Bearer " + self.key, "Content-Type": "application/json"})
        try:
            with build_opener(NoRedirect()).open(req, timeout=timeout) as response:
                return json.load(response)
        except HTTPError as exc:
            # Never read/echo provider error bodies or request headers.
            reason = {400: "请求参数不正确", 401: "认证失败", 402: "余额不足",
                      403: "访问被拒绝", 429: "请求过于频繁"}.get(exc.code, "上游服务暂时不可用")
            raise AgentError("AI 服务出错：" + reason) from None
        except (TimeoutError, URLError):
            raise AgentError("AI 服务出错：请求超时或网络连接失败") from None
        except AgentError:
            raise
        except Exception:
            raise AgentError("AI 服务出错：响应格式不正确") from None

    def _run(self, tid):
        actor = relay_client.set("builtin:" + tid)
        turn_token = expected_turn.set(tid)
        cancel = threading.Event()
        calls = prompt = completion = reasoning = 0
        deadline = time.monotonic() + 300
        try:
            message = self.chat.wait_for_message(0, cancel)
            if message.get("turn_id") != tid:
                return
            history = self.chat.snapshot()
            messages = [{"role": "system", "content": SYSTEM + "\n本轮上下文：" + json.dumps(message["context"], ensure_ascii=False)}]
            messages += [{"role": m.role, "content": m.text} for m in history.messages[-20:]]
            summaries = [p.title + "：" + p.status + ("，" + p.message if p.message else "") for p in history.proposals[-20:]]
            if summaries:
                messages[0]["content"] += "\n已有提案摘要：\n" + "\n".join(summaries)
            for _ in range(30):
                if not self._live(tid):
                    return
                calls += 1
                response = self._await(lambda: self._request(messages, min(120, max(1, deadline-time.monotonic()))), tid, deadline, cancel, request_limit=120)
                if response is None:
                    return
                usage = response.get("usage", {})
                prompt += int(usage.get("prompt_tokens", 0))
                completion += int(usage.get("completion_tokens", 0))
                reasoning += int((usage.get("completion_tokens_details") or {}).get("reasoning_tokens", 0))
                msg = response["choices"][0]["message"]
                tool_calls = msg.get("tool_calls") or []
                assistant = {"role": "assistant", "content": msg.get("content") or ""}
                # DeepSeek requires exact reasoning replay within the tool-call round only.
                if "reasoning_content" in msg:
                    assistant["reasoning_content"] = msg["reasoning_content"]
                if tool_calls:
                    assistant["tool_calls"] = tool_calls
                messages.append(assistant)
                if not tool_calls:
                    self.chat.reply(self._redact(msg.get("content") or "暂时没有得到有效回复，请再试一次。"))
                    return
                for call in tool_calls:
                    if not self._live(tid):
                        return
                    def invoke():
                        try:
                            args = json.loads(call["function"]["arguments"])
                            return self.registry.call(call["function"]["name"], args, cancel)
                        except ValueError as exc:
                            # Pydantic errors may include argument values: only intentional Chinese errors pass.
                            from pydantic import ValidationError
                            if isinstance(exc, (ValidationError, json.JSONDecodeError)):
                                return {"error": "工具参数不正确，请按参数定义修正"}
                            return {"error": self._redact(str(exc))}
                        except Exception:
                            return {"error": "工具执行失败，请检查参数和本地缓存"}
                    result = self._await(invoke, tid, deadline, cancel)
                    if not self._live(tid):
                        return
                    messages.append({"role": "tool", "tool_call_id": call["id"],
                                     "content": self._redact(json.dumps(result, ensure_ascii=False, default=str))})
            raise AgentError("AI 服务出错：已达到每轮 30 次模型调用上限")
        except Exception as exc:
            if self._live(tid):
                text = str(exc) if isinstance(exc, AgentError) else "AI 服务出错：无法完成本轮请求"
                try:
                    self.chat.reply(self._redact(text))
                except ValueError:
                    pass
        finally:
            cancel.set()
            log.info("model=%s calls=%d prompt_tokens=%d completion_tokens=%d reasoning_tokens=%d",
                     self.settings.model, calls, prompt, completion, reasoning)
            expected_turn.reset(turn_token)
            relay_client.reset(actor)
            with self.lock:
                self.running.discard(tid)

    def _redact(self, text):
        return text.replace(self.key, "[已隐藏]") if self.key else text
