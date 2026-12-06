"""Two-window Mac application. Network/service operations stay in Backend."""
import json
from pathlib import Path
import queue
import threading

import webview

from .backend import Backend, SAFE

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


class Bridge:
    def __init__(self, app):
        self._app = app

    def action(self, name):
        if name in {'real', 'sim', 'sync', 'console', 'stop', 'address', 'board:rdk', 'board:pi', 'board:p7', 'board:turn'}:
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
            js_api=Bridge(self), width=510, height=440, resizable=False,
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
        kind, status = self.backend.check()
        rev = self.backend.revision()
        mismatch = bool(status and status['code_rev'] != rev)
        state = status['state'] if status else '—'
        self.emit('render', dict(
            board=self.backend.board, host=self.backend.host, kind=kind,
            mode=('sim' if status['is_sim'] else 'real') if status else None,
            state=status['state'] if status else None,
            state_name=STATE_NAMES.get(state, state) if status else None,
            mismatch=mismatch))
        return kind, status, mismatch

    def mode(self):
        return self.ask('启动模式', f'选择{self.backend.board_name}服务的运行模式。',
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
        """Point the Mac at another board or address. Only while the current board's arm is not
        enabled (or the board is unreachable): the console would otherwise lose an arm that is
        holding or moving."""
        kind, status = self.backend.check()
        if status and status['state'] not in SAFE:
            raise RuntimeError(f'{self.backend.board_name} 上的机械臂还在使能（{STATE_NAMES.get(status["state"], status["state"])}），'
                               f'先在网页上失能，再{what}。')
        change()
        with self.lock:
            console = self.console
        if console is not None:  # the page reads the board and address when it loads
            console.evaluate_js('location.reload()')

    def switch_board(self, board):
        if board != self.backend.board:
            self.retarget('切换主控板', lambda: self.backend.switch_board(board))

    def edit_address(self):
        ip = self.ask(f'{self.backend.board_name} 的地址',
                      '换网或重启后地址变了，在这里填新的 IP。填 default 恢复默认地址。',
                      [[True, '保存'], [None, '取消']], text=self.backend.host)
        if not isinstance(ip, str) or not ip.strip() or ip.strip() == self.backend.host:
            return
        self.retarget('修改地址', lambda: self.backend.set_address(ip.strip()))

    def operate(self, name):
        if name.startswith('board:'):
            self.switch_board(name.split(':', 1)[1])
            return
        if name == 'address':
            self.edit_address()
            return
        if name == 'console':
            self.open_console()
            return
        kind, status = self.backend.check()
        if kind not in {'running', 'stopped'}:
            raise RuntimeError(f'无法确认{self.backend.board_name}服务状态，拒绝启停或同步。')
        if name in {'real', 'sim'}:
            if status and status['is_sim'] == (name == 'sim'):
                self.open_console()
                return
        if status and status['state'] not in SAFE:
            raise RuntimeError('先在网页上确认故障、失能，再切换、同步或停止服务。')
        if name in {'real', 'sim'}:
            self.backend.start(name)
        elif name == 'stop':
            if self.ask('停止服务', f'停止 {self.backend.board_name} 上的服务？停了之后网页连不上机械臂。',
                        [[True, '停止'], [None, '取消']], danger=True):
                self.backend.stop()
            return
        elif name == 'sync':
            mode = ('sim' if status['is_sim'] else 'real') if status else self.mode()
            if mode is None or self.closing.is_set():
                return
            self.backend.sync(mode)
            return
        if not self.closing.is_set():
            self.open_console()

    def initial(self):
        kind, status, mismatch = self.refresh()
        if kind == 'offline':
            if self.ask('离线编排', f'连不上{self.backend.board_name} {self.backend.host}，要离线只开编排页吗？',
                        [[True, '打开控制台'], [False, '取消']]):
                self.open_console()
        elif kind == 'stopped':
            mode = self.mode()
            if mode:
                self.operate(mode)
        elif kind == 'running':
            if mismatch and self.ask('同步代码', f'代码版本不一致，要同步并重启{self.backend.board_name}服务吗？\n须先在网页上确认故障、失能。',
                                     [[True, '同步并重启'], [False, '暂不同步']]):
                self.operate('sync')
            else:
                self.open_console()

    def run(self):
        while not self.panel.events.loaded.wait(.1):
            if self.closing.is_set():
                break
        try:
            if self.backend is None and not self.closing.is_set():
                self.backend = Backend()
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
