"""共享对话存储、领取与轮次事务；不依赖 HTTP 或 MCP。"""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
import math
import os
from pathlib import Path
import tempfile
import threading
import time
from uuid import uuid4

from shared.contracts import ChatArchive, ChatHistory, ChatMessage, ChatRequest, ChatTurn, LocalEvent

# 包装层提供调用者身份，内置助手也可用；不作为消息数据或配置保存。
relay_client = ContextVar("relay_client", default=None)
expected_turn = ContextVar("expected_turn", default=None)


class Conversation:
    def __init__(self, path: Path, emit, store):
        self.path, self.emit, self.store = path, emit, store
        self.condition = threading.Condition(threading.RLock())
        self.history = ChatArchive.model_validate_json(path.read_text()) if path.exists() else ChatArchive()
        self.known_turns = {m.turn_id for m in self.history.messages}
        self.claims: dict[str, str] = {}
        self.closed = False
        self.internal_brain = False

    def _active(self):
        t = self.history.turn
        return t if t and t.state in ("waiting", "processing") else None

    def snapshot(self):
        with self.condition:
            return ChatHistory.model_validate(self.history.model_dump(exclude={"trajectories"}))

    def _persist(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=self.path.parent, prefix=".ai-chat-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as f:
                f.write(self.history.model_dump_json(indent=2) + "\n")
            os.replace(name, self.path)
        finally:
            Path(name).unlink(missing_ok=True)

    def _broadcast(self, kind):
        self.emit(LocalEvent(kind=kind, source="ai", turn_id=self.history.turn.turn_id if self.history.turn else None,
                             chat=self.snapshot()))

    def send(self, request: ChatRequest):
        with self.condition:
            if self._active():
                raise ValueError("上一轮还没结束，请等待回复或先停止")
            text = request.text.strip()
            if not text:
                raise ValueError("消息不能为空")
            tid = str(uuid4())
            self.history.turn = ChatTurn(turn_id=tid, state="waiting")
            self.known_turns.add(tid)
            self.history.messages.append(ChatMessage(id=str(uuid4()), role="user", text=text,
                created_at=datetime.now(timezone.utc), turn_id=tid, context=request.context))
            self._persist()
            self._broadcast("chat_message")
            self._broadcast("turn_changed")
            self.condition.notify_all()
            return self.snapshot()

    def _context(self, message):
        context = message.context.model_copy(deep=True)
        if context.project_id:
            try:
                p = self.store.project(context.project_id).for_arm(context.edit_arm)
            except (KeyError, ValueError):
                return context
            context.project_name = p.name
            nodes = {n.id: n.name for n in p.nodes}
            edges = {e.id: f"{nodes.get(e.from_, e.from_)}>{nodes.get(e.to, e.to)}" for e in p.edges}
            for item in context.selection:
                item.name = (nodes if item.kind == "node" else edges).get(item.id, "已删除")
        return context

    def wait_for_message(self, timeout=600, cancel=None):
        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError("等待时间必须为非负有限秒数")
        deadline = time.monotonic() + timeout
        actor = relay_client.get()
        with self.condition:
            if actor:
                self.claims.pop(actor, None)
            while not self.closed and not (cancel and cancel.is_set()):
                t = self._active()
                permitted = not self.internal_brain or actor == "builtin:" + (t.turn_id if t else "")
                if t and t.state == "waiting" and permitted and (expected_turn.get() in (None, t.turn_id)):
                    message = next(m for m in self.history.messages if m.turn_id == t.turn_id and m.role == "user")
                    context = self._context(message)
                    t.state = "processing"
                    if actor:
                        self.claims[actor] = t.turn_id
                    self._persist()
                    self._broadcast("turn_changed")
                    return {"text": message.text, "context": context.model_dump(mode="json"), "turn_id": t.turn_id}
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.condition.wait(min(remaining, 1))
            return {"message": "没有新消息"}

    def current_turn_id(self):
        with self.condition:
            active = self._active()
            if expected_turn.get() and (not active or active.turn_id != expected_turn.get() or self.closed):
                raise ValueError("这一轮已停止或已结束")
            if active and self.internal_brain and relay_client.get() != "builtin:" + active.turn_id:
                raise ValueError("本轮由内置助手处理")
            claim = self.claims.get(relay_client.get())
            if claim and (not active or claim != active.turn_id):
                raise ValueError("这一轮已结束或已停止，请先 wait_for_message 领取下一条消息")
            return active.turn_id if active else None

    def reply(self, text: str):
        with self.condition:
            tid = self.current_turn_id()
            if not tid:
                raise ValueError("没有进行中的轮次，不能回复；请先 wait_for_message")
            if not text.strip():
                raise ValueError("回复不能为空")
            self.history.messages.append(ChatMessage(id=str(uuid4()), role="assistant", text=text.strip(),
                created_at=datetime.now(timezone.utc), turn_id=tid))
            self.history.turn.state = "replied"
            self._persist()
            self._broadcast("chat_message")
            self._broadcast("turn_changed")
            self.claims.pop(relay_client.get(), None)
            self.condition.notify_all()
            return self.snapshot()

    def current_context(self):
        with self.condition:
            tid = self.current_turn_id()
            if not tid:
                return None
            return next(m.context for m in self.history.messages if m.turn_id == tid and m.role == "user")

    def record_draft(self, project_id):
        with self.condition:
            if not self.current_turn_id():
                raise ValueError("没有进行中的规划轮次")
            self.history.turn.draft_project_id = project_id
            self._persist()
            self._broadcast("turn_changed")

    def origin_client(self):
        with self.condition:
            t = self._active()
            if not t:
                return None
            m = next(m for m in self.history.messages if m.turn_id == t.turn_id and m.role == "user")
            return m.context.client_id if m.context else None

    def stop(self):
        with self.condition:
            if self._active():
                self.history.turn.state = "stopped"
                for p in self.history.proposals:
                    if p.turn_id == self.history.turn.turn_id and p.status == "pending":
                        p.status, p.message = "cancelled", "本轮已停止"
                self._persist()
                self._broadcast("turn_changed")
                self.condition.notify_all()
            return self.snapshot()

    def clear(self):
        with self.condition:
            if any(p.status == "executing" for p in self.history.proposals):
                raise ValueError("操作结果尚未返回，请等卡片执行结束再清空对话")
            self.stop()
            self.history = ChatArchive()
            self._persist()
            self._broadcast("chat_cleared")
            return self.snapshot()

    def locked(self, project_id):
        t = self._active()
        if not t:
            return False
        message = next(m for m in self.history.messages if m.turn_id == t.turn_id and m.role == "user")
        return project_id in t.project_ids or (message.context and message.context.project_id == project_id)

    @contextmanager
    def project_write(self, project_id, source, turn_id):
        # Stop may arrive during planning; only the short commit is serialized with it.
        with self.condition:
            if source == "ai":
                if turn_id in self.known_turns and (not self._active() or self.history.turn.turn_id != turn_id):
                    raise ValueError("这一轮已结束或已停止，本次改动没有保存")
            elif self.locked(project_id):
                raise ValueError("AI 正在修改")
            yield

    def record_project(self, event):
        with self.condition:
            t = self._active()
            if event.source == "ai" and t and event.turn_id == t.turn_id and event.project_id not in t.project_ids:
                t.project_ids.append(event.project_id)
                self._persist()
                self._broadcast("turn_changed")  # lock affected pages before replacing their project

    def interrupt_restart(self):
        with self.condition:
            t = self._active()
            if not t:
                return
            tid = t.turn_id
            self.stop()
            self.history.messages.append(ChatMessage(id=str(uuid4()), role="assistant",
                text="服务重启，这一轮已中断", created_at=datetime.now(timezone.utc), turn_id=tid))
            self._persist()
            self._broadcast("chat_message")

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify_all()
