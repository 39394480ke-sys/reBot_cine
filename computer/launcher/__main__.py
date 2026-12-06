"""Two-window Mac application. Network/service operations stay in Backend."""
import json
import math
from pathlib import Path
import queue
import threading

import webview

from .backend import BOARD_NAMES, Backend, SAFE
from computer.arms import BOARDS

ASSETS = Path(__file__).parent
STATE_NAMES = dict(DISCONNECTED="驱动未连接", DISABLED="未使能", HOLD="保持",
                   GRAVITY_COMP="手推", TELEOP="遥控中", MOVING_TO_START="移到起点", MOVING_TO_POSE="前往姿态",
                   PARKING="回停放位中", CALIBRATING="负载校准中", RUNNING="运行中",
                   PAUSED="暂停", FAULT="故障")


def configure_macos():
    """Set identity before Cocoa creates menus; extend the pinned WebKit delegate."""
    from Foundation import NSBundle, NSProcessInfo
    NSProcessInfo.processInfo().setProcessName_("reBot_cine")
    info = NSBundle.mainBundle().infoDictionary()
    info['CFBundleName'] = 'reBot_cine'
    info['CFBundleDisplayName'] = 'reBot_cine'
    info['NSCameraUsageDescription'] = '在控制台显示相机监视器画面。'
    from webview.platforms import cocoa
    import WebKit

    # A Python-hosted process is already registered with LaunchServices as Python.
    # NSProcessInfo/NSBundle alone change menus, but not the Dock's cached name.
    # This macOS SPI has no public equivalent; leave a diagnostic if unavailable.
    import ctypes
    import logging
    try:
        services = ctypes.CDLL('/System/Library/Frameworks/CoreServices.framework/'
                               'Frameworks/LaunchServices.framework/LaunchServices')
        services._LSGetCurrentApplicationASN.restype = ctypes.c_void_p
        services._LSGetCurrentApplicationASN.argtypes = []
        setter = services._LSSetApplicationInformationItem
        setter.restype = ctypes.c_int32
        setter.argtypes = [ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p,
                           ctypes.c_void_p, ctypes.c_void_p]
        key = ctypes.c_void_p.in_dll(services, '_kLSDisplayNameKey')
        core = ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
        core.CFStringCreateWithCString.restype = ctypes.c_void_p
        core.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        core.CFRelease.argtypes = [ctypes.c_void_p]
        name = core.CFStringCreateWithCString(None, b'reBot_cine', 0x08000100)
        try:
            result = setter(-2, services._LSGetCurrentApplicationASN(), key, name, None)
        finally:
            core.CFRelease(name)
        if result:
            raise RuntimeError(f'LaunchServices returned {result}')
    except (AttributeError, OSError, ValueError, RuntimeError) as error:
        logging.getLogger(__name__).warning('无法更新 Dock 名称：%s', error)

    class CineBrowserDelegate(cocoa.BrowserView.BrowserDelegate):
        def webView_requestMediaCapturePermissionForOrigin_initiatedByFrame_type_decisionHandler_(
                self, view, origin, frame, capture_type, decision):
            # Grant only the console's own local origin, never arbitrary navigation.
            from urllib.parse import urlsplit
            url = urlsplit(view.pywebview_window.original_url or '')
            allowed = (origin.protocol() == url.scheme and origin.host() == url.hostname
                       and origin.port() == (url.port or 80)
                       and url.hostname in {'localhost', '127.0.0.1'})
            decision(WebKit.WKPermissionDecisionGrant if allowed else WebKit.WKPermissionDecisionDeny)

    cocoa.BrowserView.BrowserDelegate = CineBrowserDelegate


ARM_ACTIONS = {'real', 'sim', 'sync', 'stop', 'address', 'board', 'base', 'remove'}
PANEL_H = {1: 440, 2: 700}  # panel window height for one and two arms


class Bridge:
    def __init__(self, app):
        self._app = app

    def action(self, name):
        """console, add (a second arm), or ARM:ACTION, e.g. b:sim, a:address."""
        arm, _, what = name.partition(':')
        if name in {'console', 'add'} or (arm in {'a', 'b'} and what in ARM_ACTIONS):
            self._app.enqueue(name)

    def answer(self, value):
        self._app.answer = value
        self._app.answered.set()


class Application:
    def __init__(self, backend=None):
        self.backend = backend
        self.jobs = queue.Queue()
        self.lock = threading.RLock()
        self.closing = threading.Event()
        self.answered = threading.Event()
        self.answer = None
        self.finished = False
        self.refresh_pending = False
        self.console = None
        self.panel = webview.create_window(
            'reBot_cine · 控制面板', html=(ASSETS / 'panel.html').read_text(),
            js_api=Bridge(self), width=510, height=PANEL_H[1], resizable=False,
            background_color='#121416')
        self.panel.events.closing += self.close
        self.panel.events.closed += self.close

    def emit(self, method, value):
        if not self.closing.is_set():
            self.panel.evaluate_js(f'window.{method}({json.dumps(value, ensure_ascii=False)})')

    def ask(self, title, message, choices, text=None, danger=False):
        """With text: the dialog has an input starting with it, and the first choice answers
        with what was typed. danger: the first choice is drawn as destructive."""
        self.answer = None
        self.answered.clear()
        self.emit('ask', dict(title=title, message=message, choices=choices, text=text, danger=danger))
        while not self.answered.wait(.1):
            if self.closing.is_set():
                return None
        return self.answer

    def enqueue(self, name):
        with self.lock:
            if self.closing.is_set():
                return
            if name == 'refresh':
                if self.refresh_pending:
                    return
                self.refresh_pending = True
            self.jobs.put(name)

    def refresh(self):
        """Check every arm's board; returns {arm id: (kind, status, mismatch)}."""
        rev = self.backend.revision()
        results, rows = {}, []
        for a in self.backend.arms:
            kind, status = a.check()
            mismatch = bool(status and status['code_rev'] != rev)
            state = status['state'] if status else '—'
            results[a.id] = (kind, status, mismatch)
            rows.append(dict(
                id=a.id, name=a.name, board=a.board, host=a.host, kind=kind,
                mode=('sim' if status['is_sim'] else 'real') if status else None,
                state=status['state'] if status else None,
                state_name=STATE_NAMES.get(state, state) if status else None,
                mismatch=mismatch))
        self.emit('render', dict(arms=rows))
        return results

    def mode(self, a):
        return self.ask('启动模式', f'选择{a.title}服务的运行模式。',
                        [['real', '真机'], ['sim', '仿真'], [None, '取消']])

    def open_console(self):
        url = self.backend.open_local()
        with self.lock:
            if self.closing.is_set():
                return
            if self.console is not None:
                self.console.restore()
                self.console.show()
                return
            window = webview.create_window('reBot_cine · 控制台', url, width=1440,
                                           height=900, min_size=(960, 640), background_color='#121416')
            self.console = window
            def closed():
                with self.lock:
                    if self.console is window:
                        self.console = None
            window.events.closed += closed

    def retarget(self, what, change):
        """Change the arm list (an address, a board type, an arm added or removed). Only while no arm
        is enabled (or its board is unreachable): the console page reloads to read the list again,
        and would otherwise drop an arm that is holding or moving."""
        for a in self.backend.arms:
            kind, status = a.check()
            if status and status['state'] not in SAFE:
                raise RuntimeError(f'{a.title}上的机械臂还在使能（{STATE_NAMES.get(status["state"], status["state"])}），'
                                   f'先在网页上失能，再{what}。')
        change()
        self.panel.resize(510, PANEL_H[len(self.backend.arms)])
        with self.lock:
            console = self.console
        if console is not None:  # the page reads the arm list when it loads
            console.evaluate_js('location.reload()')

    def edit_address(self, a):
        ip = self.ask(f'{a.title}的地址',
                      '换网或重启后地址变了，在这里填新的 IP。填 default 恢复这种主控板的默认地址。',
                      [[True, '保存'], [None, '取消']], text=a.host)
        if not isinstance(ip, str) or not ip.strip() or ip.strip() == a.host:
            return
        self.retarget('修改地址', lambda: self.backend.set_address(a.id, ip.strip()))

    def edit_base(self, a):
        """Base position on the shared table, for the check between the two arms. Shown and typed in
        mm and degrees; arms.json keeps m and rad."""
        b = a.base
        now = f'{b.x * 1000:.0f} {b.y * 1000:.0f} {math.degrees(b.yaw):.1f}' if b else ''
        text = self.ask(f'{a.name} 臂的底座位置',
                        '两台臂放在同一张桌上的位置：x、y（毫米）和朝向（度，绕竖直轴，逆时针为正），空格隔开，'
                        '例如 0 -920 90。两台都填了，编排时才查两台之间的碰撞。清空就是不查。',
                        [[True, '保存'], [None, '取消']], text=now)
        if not isinstance(text, str) or text.strip() == now:
            return
        if not text.strip():
            base = None
        else:
            try:
                x, y, yaw = (float(v) for v in text.replace(',', ' ').split())
            except ValueError:
                raise RuntimeError('要填三个数：x 毫米、y 毫米、朝向度数，例如 0 -920 90')
            base = {'x': x / 1000, 'y': y / 1000, 'yaw': math.radians(yaw)}
        self.backend.set_base(a.id, base)  # read at each plan: no arm needs to be disabled, no page reload

    def pick_board(self, title, message):
        return self.ask(title, message, [[b, n] for b, n in BOARD_NAMES.items()] + [[None, '取消']])

    def edit_board(self, a):
        board = self.pick_board(f'{a.name} 臂的主控板', f'现在是{a.board_name}。换了类型，地址也换成那种主控板的默认地址，之后可以再改。')
        if board and board != a.board:
            self.retarget('换主控板', lambda: self.backend.set_board(a.id, board))

    def add_arm(self):
        board = self.pick_board('添加 B 臂', '第二台臂用的是哪种主控板？')
        if not board:
            return
        ip = self.ask('B 臂的地址', '填 B 臂主控板的 IP。两台臂不能用同一个地址。',
                      [[True, '添加'], [None, '取消']], text=BOARDS[board][0])
        if isinstance(ip, str) and ip.strip():
            self.retarget('添加 B 臂', lambda: self.backend.add_arm(board, ip.strip()))

    def remove_arm(self, a):
        if self.ask(f'移除 {a.name} 臂', f'从臂清单里去掉 {a.name} 臂（{a.host}）？板子上的服务和数据不动。',
                    [[True, '移除'], [None, '取消']], danger=True):
            self.retarget(f'移除 {a.name} 臂', lambda: self.backend.remove_arm(a.id))

    def operate(self, name):
        if name == 'console':
            self.open_console()
            return
        if name == 'add':
            self.add_arm()
            return
        arm_id, _, name = name.partition(':')
        a = self.backend.arm(arm_id)
        if name == 'address':
            self.edit_address(a)
            return
        if name == 'board':
            self.edit_board(a)
            return
        if name == 'base':
            self.edit_base(a)
            return
        if name == 'remove':
            self.remove_arm(a)
            return
        kind, status = a.check()
        if kind not in {'running', 'stopped'}:
            raise RuntimeError(f'无法确认{a.title}服务状态，拒绝启停或同步。')
        if name in {'real', 'sim'}:
            if status and status['is_sim'] == (name == 'sim'):
                self.open_console()
                return
        if status and status['state'] not in SAFE:
            raise RuntimeError(f'先在网页上确认 {a.name} 臂的故障、失能，再切换、同步或停止服务。')
        if name in {'real', 'sim'}:
            a.start(name)
        elif name == 'stop':
            if self.ask('停止服务', f'停止{a.title}上的服务？停了之后网页连不上这台机械臂。',
                        [[True, '停止'], [None, '取消']], danger=True):
                a.stop()
            return
        elif name == 'sync':
            mode = ('sim' if status['is_sim'] else 'real') if status else self.mode(a)
            if mode is None or self.closing.is_set():
                return
            a.sync(mode)
            return
        if not self.closing.is_set():
            self.open_console()

    def initial(self):
        results = self.refresh()
        if all(kind == 'offline' for kind, _, _ in results.values()):
            where = '、'.join(f'{a.title} {a.host}' for a in self.backend.arms)
            if self.ask('离线编排', f'连不上{where}，要离线只开编排页吗？',
                        [[True, '打开控制台'], [False, '取消']]):
                self.open_console()
            return
        for a in self.backend.arms:
            kind, status, mismatch = results[a.id]
            if self.closing.is_set():
                return
            if kind == 'stopped':
                mode = self.mode(a)
                if mode:
                    a.start(mode)
            elif kind == 'running' and mismatch and self.ask(
                    '同步代码', f'{a.title}的代码版本不一致，要同步并重启服务吗？\n须先在网页上确认故障、失能。',
                    [[True, '同步并重启'], [False, '暂不同步']]):
                a.sync('sim' if status['is_sim'] else 'real')
        if not self.closing.is_set():
            self.open_console()

    def run(self):
        while not self.panel.events.loaded.wait(.1):
            if self.closing.is_set():
                break
        try:
            if self.backend is None and not self.closing.is_set():
                self.backend = Backend()
            if self.backend is not None:
                self.panel.resize(510, PANEL_H[len(self.backend.arms)])
        except Exception as error:
            self.ask('启动失败', str(error), [[None, '确定']])
            self.close()
        self.jobs.put('initial')
        def ticker():
            while not self.closing.wait(2):
                self.enqueue('refresh')
        threading.Thread(target=ticker, daemon=True).start()
        while not self.closing.is_set():
            name = self.jobs.get()
            if self.closing.is_set():
                break
            error_message = None
            try:
                if name == 'initial':
                    self.initial()
                elif name == 'refresh':
                    self.refresh()
                else:
                    self.emit('progress', '正在处理…')
                    self.operate(name)
            except Exception as error:
                error_message = str(error)
            finally:
                if name == 'refresh':
                    with self.lock:
                        self.refresh_pending = False
                elif not self.closing.is_set():
                    self.emit('progress', '')
                    try:
                        self.refresh()
                    except Exception as error:
                        self.emit('progress', str(error))
            if error_message and not self.closing.is_set():
                self.ask('操作失败', error_message, [[None, '确定']])
        try:
            if self.backend:
                self.backend.close()
        finally:
            self.finished = True
            for window in list(webview.windows):
                window.destroy()

    def close(self):
        if self.finished:
            return True
        self.closing.set()
        self.answered.set()
        self.jobs.put('quit')
        return False


def main(backend=None):
    configure_macos()
    app = Application(backend)
    webview.start(app.run, icon=str(ASSETS / 'icon.png'))


if __name__ == '__main__':
    main()
