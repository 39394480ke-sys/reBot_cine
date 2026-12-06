"""The executor: state machine, control ownership and the control loop.

It runs its own thread at the trajectory sample rate. Every cycle it reads the driver,
works out one JointCommand for the current state, and sends it. The service calls the
public methods from other threads; one lock keeps them and the loop apart.

The executor never reads files: the service hands it the RobotConfig and CameraProfile.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from typing import Callable

import numpy as np

from pi.driver import make_driver
from shared.contracts import (
    CalibProgress,
    CalibResult,
    CameraProfile,
    CameraRef,
    Command,
    CommandResult,
    CommandType,
    ErrorCode,
    Fault,
    JointCommand,
    Pose,
    RobotConfig,
    RobotState,
    RobotStatus,
    TeleopCmd,
    Trajectory,
)
from shared.validation import ArmModel, check_joint_limits, check_workspace, se3_to_pose

from .motion import JointMotion, Playback, brake_for_limits, scaled_limits
from .teleop import Teleop
from .upload_check import UploadChecker

log = logging.getLogger("executor")

S = RobotState
P2P_STATES = (S.MOVING_TO_START, S.MOVING_TO_POSE, S.PARKING, S.CALIBRATING)  # Ruckig point-to-point moves

# payload calibration (data doc, section 四 2)
CALIB_SETTLE = 0.5  # s, wait at each pose before sampling
CALIB_SAMPLE = 2.0  # s, average the torques this long
CALIB_MAX_MASS = 1.5  # kg
CALIB_MAX_RMS = 0.5  # N·m, fit residual
CALIB_MASS_TOL = 0.2  # relative difference to mass_measured, when it is filled in
# giving up control: the arm has to be measured still, the state name alone does not show it
SETTLE_TIME = 0.3  # s
# Teleop is planned every TELEOP_EVERY control cycles (10 ms at 200 Hz); the velocity holds in
# between. The cartesian IK takes ~3 ms on an A55 board, too close to the 5 ms cycle.
TELEOP_EVERY = 2
SETTLE_TOL = 0.003  # rad (0.17°), range over SETTLE_TIME: above the encoder step and the sway left in HOLD
SETTLE_GAP = 0.05  # s, a longer hole in the readings is no proof of stillness
MAX_START_AHEAD = 2.0  # s, a timed start no further ahead than this (dual-arm design, 六之二)
SETTLE_GIVE_UP = 20.0  # s after the automatic release was due: not still by then is a fault
NO_CAMERA = "none"
# Trajectory gripper channel (Trajectory.gripper): a thread outside the control loop sends the
# closure for the playback time this often, whenever it has moved on by GRIPPER_STEP. The SDK
# calls block up to a second, so never in the 5 ms cycle.
GRIPPER_PERIOD = 0.05  # s
GRIPPER_STEP = 0.01  # closure
GRIPPER_STATES = (S.MOVING_TO_START, S.RUNNING, S.PAUSED)


def gripper_at(keys, t: float) -> float | None:
    """Closure of the trajectory's gripper keys at time t; None before the first key."""
    if not keys or t < keys[0].time:
        return None
    for a, b in zip(keys, keys[1:]):
        if t < b.time:
            return a.closure if b.time <= a.time else a.closure + (b.closure - a.closure) * (t - a.time) / (b.time - a.time)
    return keys[-1].closure


class Rejected(Exception):
    def __init__(self, code: ErrorCode | None, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class Executor:
    def __init__(self, driver_name: str, config: RobotConfig, camera: CameraProfile):
        self.driver = make_driver(driver_name, config)
        self.n = len(config.joint_names)
        self.lock = threading.RLock()
        self.state = S.DISCONNECTED
        self.owner: str | None = None
        self.owner_lost_at: float | None = None  # control channel of the owner is down since
        self.gripper_busy = False
        self.gripper_closure: float | None = None  # last closure sent (RobotStatus.gripper_closure)
        self.fault: Fault | None = None
        self.traj: Trajectory | None = None
        self.playback: Playback | None = None
        self.braking = False  # stopping a move with Ruckig, then HOLD
        self.start_at: float | None = None  # timed start waiting in HOLD, Unix time (dual-arm design, 六之二)
        self.move_target: np.ndarray | None = None
        self.teleop_cmd: TeleopCmd | None = None
        self.teleop_recv = 0.0
        self.teleop_lost = False  # control channel lost or released: the next teleop cycle stops, locked
        self.q_meas = np.zeros(self.n)
        self.hold_q = np.zeros(self.n)
        self.q_cmd = np.zeros(self.n)
        self.dq_cmd = np.zeros(self.n)
        self.cam_se3 = None
        self.tau_meas = np.zeros(self.n)
        self.calib: dict | None = None  # payload calibration in progress
        self.calib_result: CalibResult | None = None
        # fitted payload of this calibration, saved and applied only once back at rest (data doc, 负载校准)
        self.candidate: dict | None = None  # {"camera", "mass", "com", "rms", "log"}
        # set by the service:
        #   on_payload(camera, samples, mass, com, rms, status) -> raw-data log path (written at the fit)
        #   save_payload(camera, mass, com) -> the saved profile (version + 1); raises when it fails
        #   note_payload(log path, status): record in the log whether the result was applied
        self.on_payload: Callable[..., str | None] | None = None
        self.save_payload: Callable[..., CameraProfile] | None = None
        self.note_payload: Callable[[str, str], None] | None = None
        self._uploaded_path = None
        self._rate_job = None
        self._rate_wake = threading.Event()
        self._rate_worker_thread = None
        self.rate_replans = 0
        self.rate_build_seconds = []
        self.overruns = 0
        self._seg: dict[str, float] = {}  # this cycle's segment times, s
        self._teleop_tick = 0  # counts control cycles in TELEOP, plans on every TELEOP_EVERY-th
        self._teleop_last: tuple[np.ndarray, bool] | None = None
        self.timing = {}  # segment -> [sum s, max s, count] since the last 10 s report
        self._worst: tuple[float, dict] = (0.0, {})  # slowest cycle of the report: total, segments
        self.recent: deque[tuple[float, np.ndarray]] = deque()  # measured angles of the last SETTLE_TIME
        self.settle_from = self.state_since = time.monotonic()  # no release sooner than SETTLE_TIME after this
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._upload_checker = UploadChecker()
        self._apply_config(config, camera)

    # ── lifecycle ───────────────────────────────────────────────────────

    def start(self) -> None:
        self._upload_checker.start()
        try:
            self.driver.connect()
            self.q_meas = np.asarray(self.driver.read().q)
            self.q_cmd = self.q_meas.copy()
            self._set_state(S.DISABLED)
        except Exception as e:  # stays DISCONNECTED
            log.error("驱动连接失败：%s", e)
        self._rate_worker_thread = threading.Thread(target=self._rate_worker, name="rate-planner", daemon=True)
        self._rate_worker_thread.start()
        self._gripper_thread = threading.Thread(target=self._gripper_follow, name="gripper", daemon=True)
        self._gripper_thread.start()
        self._thread = threading.Thread(target=self._run, name="executor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._rate_wake.set()
        if self._rate_worker_thread:
            self._rate_worker_thread.join(timeout=1.0)
        if getattr(self, "_gripper_thread", None):
            self._gripper_thread.join(timeout=2.0)
        if self._thread:
            self._thread.join(timeout=1.0)
        self.driver.close()
        self._upload_checker.stop()

    # ── called by the service ───────────────────────────────────────────

    def status(self) -> RobotStatus:
        with self.lock:
            playing = self.state in (S.RUNNING, S.PAUSED) and self.playback is not None
            return RobotStatus(
                state=self.state,
                is_sim=self.driver.is_sim,
                gripper_available=self.driver.gripper_available,
                gripper_busy=self.gripper_busy,
                gripper_closure=self.gripper_closure,
                q=self.q_meas.tolist(),
                q_cmd=self.q_cmd.tolist(),
                camera_pose=se3_to_pose(self.cam_se3) if self.cam_se3 is not None else self._zero_pose(),
                owner=self.owner,
                traj_id=self.traj.id if self.traj else None,
                traj_time=self.playback.s if playing else None,
                start_at=self.start_at,
                fault=self.fault,
                calib_progress=(CalibProgress(done=min(self.calib["i"], len(self.calib["poses"])), total=len(self.calib["poses"]))
                                if self.state == S.CALIBRATING and self.calib else None),
                calib_result=self.calib_result,
                robot_config_version=self.config.version,
                camera=CameraRef(name=self.camera.name, version=self.camera.version),
            )

    def handle(self, client_id: str, page, cmd: Command) -> CommandResult:
        """Commands that only touch the executor (not set_camera / save_keypose)."""
        if cmd.type == CommandType.UPLOAD:
            return self._upload(client_id, page, cmd)
        if cmd.type in (CommandType.GRIPPER_OPEN, CommandType.GRIPPER_CLOSE):
            return self._gripper(client_id, page, cmd)
        with self.lock:
            try:
                message = self._handle(client_id, page, cmd)
                return CommandResult(request_id=cmd.request_id, ok=True, message=message or "")
            except Rejected as r:
                return CommandResult(request_id=cmd.request_id, ok=False, error_code=r.code, message=r.message)

    def _gripper(self, client_id, page, cmd):
        # Service command worker, outside the 200 Hz loop. Keep status and arm holding live
        # during SDK RPCs; reserve the operation so no other page can start motion meanwhile.
        reserved = False
        try:
            with self.lock:
                self._need_owner(client_id, page)
                self._need_state(S.HOLD)
                if not self.driver.gripper_available:
                    raise Rejected(ErrorCode.BAD_STATE, "未检测到支持的夹爪（仿真要加 --sim-gripper 才有夹爪）")
                self.gripper_busy = reserved = True
            self.driver.prepare_gripper()
            with self.lock:
                self._need_page(page)
                if client_id != self.owner or self.owner_lost_at is not None:
                    raise Rejected(ErrorCode.NOT_OWNER, "控制连接已断开，夹爪指令未发送")
                self._need_state(S.HOLD)
            opened = cmd.type == CommandType.GRIPPER_OPEN
            closure = 0.0 if opened else cmd.payload.closure
            self.driver.set_gripper(closure)
            with self.lock:
                self.gripper_closure = closure
            action = "张开" if opened else f"闭合 {closure:.0%}"
            return CommandResult(request_id=cmd.request_id, ok=True,
                                 message=f"夹爪{action}指令已发送")
        except Rejected as exc:
            return CommandResult(request_id=cmd.request_id, ok=False, error_code=exc.code, message=exc.message)
        except Exception as exc:
            log.warning("夹爪指令失败：%s", exc)
            return CommandResult(request_id=cmd.request_id, ok=False, message=f"夹爪指令失败：{exc}")
        finally:
            if reserved:
                with self.lock:
                    self.gripper_busy = False

    def _gripper_follow(self) -> None:
        """Thread: while a trajectory with gripper keys plays (or moves to its start), send the
        gripper the closure for the playback time. The arm's motion never waits for it; a failed
        call is logged and the next one is tried a period later."""
        run = None  # the trajectory being followed and whether its gripper is prepared
        sent: float | None = None
        warned = False
        while not self._stop.wait(GRIPPER_PERIOD):
            with self.lock:
                traj = self.traj
                active = (traj is not None and traj.gripper and self.state in GRIPPER_STATES
                          and self.driver.gripper_available and not self.gripper_busy)
                if active:
                    playing = self.state != S.MOVING_TO_START and self.playback is not None
                    target = gripper_at(traj.gripper, self.playback.s if playing else 0.0)
            if not active:
                run, sent, warned = None, None, False
                continue
            if target is None or (sent is not None and abs(target - sent) < GRIPPER_STEP
                                  and not (target in (0.0, 1.0) and target != sent)):
                continue
            try:
                if run != traj.id:
                    self.driver.prepare_gripper()
                    run = traj.id
                self.driver.set_gripper(target)
                sent = target
                with self.lock:
                    self.gripper_closure = target
            except Exception as e:
                if not warned:
                    log.warning("轨迹里的夹爪指令没发出去：%s", e)
                    warned = True

    def _upload(self, client_id, page, cmd):
        try:
            with self.lock:
                self._need_owner(client_id, page)
                self._need_state(S.HOLD)
                if cmd.payload.gripper and not self.driver.is_sim and not self.driver.gripper_available:
                    raise Rejected(ErrorCode.BAD_STATE, "轨迹里有夹爪动作，但这台臂没检测到夹爪")
                config, camera = self.config, self.camera
            # In another process: a long check here would starve the control loop (see upload_check).
            try:
                problem, path = self._upload_checker.check(cmd.payload, config, camera)
            except RuntimeError as exc:
                raise Rejected(None, str(exc)) from exc
            if problem:
                raise Rejected(problem.code, problem.message)
            with self.lock:
                self._need_owner(client_id, page)
                self._need_state(S.HOLD)
                if config is not self.config or camera is not self.camera:
                    raise Rejected(ErrorCode.VERSION_MISMATCH, "配置已经改变，请重新上传")
                self.traj, self._uploaded_path = cmd.payload, path
                self.start_at = None
            return CommandResult(request_id=cmd.request_id, ok=True, message="轨迹复核通过，样条已准备")
        except Rejected as exc:
            return CommandResult(request_id=cmd.request_id, ok=False, error_code=exc.code, message=exc.message)

    def move_to(self, client_id: str, page, q) -> None:
        """Validate a joint-space move from the holding target. Raises Rejected."""
        with self.lock:
            self._need_owner(client_id, page)
            self._need_state(S.HOLD)
            config, camera = self.config, self.camera
            start = self.hold_q.copy()
        # A pose at a limit (the parking pose, a saved key pose) can read a hair past it:
        # pull it in when it is within start_tolerance.
        if len(q) != len(config.joint_names):
            raise Rejected(ErrorCode.VERSION_MISMATCH, "关节角个数与当前配置不一致")
        lo, hi = np.asarray(config.q_min), np.asarray(config.q_max)

        def pull_in(x):
            near = (x >= lo - config.start_tolerance) & (x <= hi + config.start_tolerance)
            return np.where(near, np.clip(x, lo, hi), x)

        target = pull_in(np.asarray(q, dtype=float))
        problem = check_joint_limits(target, config)
        if problem:
            raise Rejected(problem.code, problem.message)
        steps = max(1, math.ceil(float(np.max(np.abs(target - start))) / 0.02))
        samples = np.linspace(pull_in(start), target, steps + 1)
        problem = check_joint_limits(samples, config) or check_workspace(samples, config, camera, ArmModel(config))
        if problem:
            raise Rejected(problem.code, problem.message)
        with self.lock:
            self._need_owner(client_id, page)
            self._need_state(S.HOLD)
            if config is not self.config or camera is not self.camera:
                raise Rejected(ErrorCode.VERSION_MISMATCH, "配置或相机已经改变，请重新前往")
            if not np.array_equal(start, self.hold_q):
                raise Rejected(ErrorCode.BAD_STATE, "保持位置已经改变，请重新前往")
            self._start_move(S.MOVING_TO_POSE, target)

    def set_camera(self, client_id: str, page, camera: CameraProfile) -> None:
        """set_camera command. Raises Rejected."""
        with self.lock:
            self._need_owner(client_id, page)
            self._need_state(S.DISABLED, S.HOLD)
            self._apply_config(self.config, camera)
            log.info("相机切换为 %s v%d", camera.name, camera.version)

    def update_config(self, config: RobotConfig | None = None, camera: CameraProfile | None = None) -> None:
        """New config or a new version of the mounted camera, from the storage API. Raises Rejected."""
        with self.lock:
            self._need_state(S.DISABLED, S.HOLD, S.DISCONNECTED)
            self._apply_config(config or self.config, camera or self.camera)

    def keypose_snapshot(self, client_id: str, page) -> tuple[list[float], Pose, CameraRef]:
        """save_keypose: measured joints and camera pose. Raises Rejected."""
        with self.lock:
            self._need_owner(client_id, page)
            self._need_state(S.HOLD, S.GRAVITY_COMP)
            return (self.q_meas.tolist(), se3_to_pose(self.cam_se3),
                    CameraRef(name=self.camera.name, version=self.camera.version))

    def check_owner(self, client_id: str, page) -> None:
        with self.lock:
            self._need_owner(client_id, page)

    def teleop(self, client_id: str, cmd: TeleopCmd) -> bool:
        """False for malformed axes; valid but unavailable commands are still sequenced."""
        with self.lock:
            if len(cmd.axes) != (self.n if cmd.mode == "joint" else 6):
                return False  # malformed: do not renew timeout or consume seq
            if client_id != self.owner or self.owner_lost_at is not None:
                return True
            if self.gripper_busy:
                return True
            if self.state == S.HOLD and cmd.deadman:
                self._set_state(S.TELEOP)
                self.motion.reset(self.hold_q)
                self.motion.set_limits(*scaled_limits(self.config, self.config.teleop_v_scale))
                self.teleop_ctl.begin(self.hold_q)
            if self.state == S.TELEOP:
                self.teleop_cmd = cmd
                self.teleop_recv = time.monotonic()
            return True

    def client_connected(self, client_id: str) -> None:
        with self.lock:
            if client_id == self.owner:
                self.owner_lost_at = None

    def client_disconnected(self, client_id: str) -> None:
        with self.lock:
            if client_id == self.owner and self.owner_lost_at is None:
                self.owner_lost_at = time.monotonic()
                self._drop_teleop()  # at once: a quick reconnect must not keep the old input
                self.start_at = None
                log.warning("控制权持有者断线")

    # ── commands ────────────────────────────────────────────────────────

    def _handle(self, client_id: str, page, cmd: Command) -> str | None:
        t = cmd.type
        if t == CommandType.ACQUIRE_CONTROL:
            self._need_page(page)
            if self.owner not in (None, client_id):
                raise Rejected(ErrorCode.NOT_OWNER, "控制权在另一个网页")
            self.owner, self.owner_lost_at = client_id, None
            return None
        self._need_owner(client_id, page)

        if t == CommandType.RELEASE_CONTROL:
            if not self._releasable():
                raise self._release_refused()
            self.owner = None
            self._drop_teleop()
            self.start_at = None
        elif t == CommandType.ENABLE:
            self._need_state(S.DISABLED)
            if not self.driver.is_sim and not self.config.calibrated:
                raise Rejected(ErrorCode.BAD_STATE, "配置还没标定，真机只能读数")
            self._need_valid_reading("不能使能")
            self.driver.enable()
            self._hold(self.q_meas)
        elif t == CommandType.DISABLE:
            self._need_state(S.HOLD)
            self._start_move(S.PARKING, self.config.parking_q)
        elif t == CommandType.GRAVITY_COMP_ON:
            self._need_state(S.HOLD)
            # the P7 compensates gravity itself and has no payload setting: a light camera needs no calibration
            if self.config.real_driver != "airbot_p7" and not self.camera.is_calibrated():
                raise Rejected(ErrorCode.CAMERA_NOT_CALIBRATED, f"相机 {self.camera.name} 还没做负载校准")
            self._set_state(S.GRAVITY_COMP)
        elif t == CommandType.GRAVITY_COMP_OFF:
            self._need_state(S.GRAVITY_COMP)
            self._need_valid_reading("先不切到保持")
            self._hold(self.q_meas)
        elif t == CommandType.UPLOAD:
            raise RuntimeError("upload must use the outside-lock preparation path")
        elif t == CommandType.START:
            return self._start(cmd.payload.start_at if cmd.payload else None)
        elif t == CommandType.PAUSE:
            if self.state == S.RUNNING:
                self._queue_rate(0.0)
            elif self.state in P2P_STATES:
                self.braking = True
            else:
                raise self._bad_state()
        elif t == CommandType.RESUME:
            self._need_state(S.PAUSED)
            if self.braking:
                raise Rejected(ErrorCode.BAD_STATE, "正在停下，停稳后回到原地保持，不能继续")
            self._queue_rate(1.0)
        elif t == CommandType.ABORT:
            if self.state == S.HOLD and self.start_at is not None:
                self.start_at = None  # a timed start that has not begun
                return None
            self._need_state(S.PAUSED, S.CALIBRATING)
            if self.state == S.CALIBRATING:
                self.braking = True  # stop with Ruckig, then HOLD; the samples are dropped
            else:
                self._abort_playback()
        elif t == CommandType.ACK_FAULT:
            self._need_state(S.FAULT)
            lost = self.fault is not None and self.fault.code == ErrorCode.POWER_LOSS
            if lost:  # the motors were off: old commands are void, start again from DISABLED
                try:
                    self.driver.disable()
                except Exception as e:
                    raise Rejected(ErrorCode.POWER_LOSS, f"失能没成功，掉电故障先不清除：{e}")
                self._set_state(S.DISABLED)
            else:
                self._need_valid_reading("故障先不清除")
                self._hold(self.q_meas)
            self.fault = None
        elif t == CommandType.CALIBRATE_PAYLOAD:
            self._need_state(S.HOLD)
            poses = [np.asarray(p, dtype=float) for p in self.config.payload_calib_q]
            self._drop_candidate("开始了新的校准")
            self.calib = {"poses": poses, "i": 0, "phase": "move", "t": 0.0, "q": [], "tau": [], "samples": []}
            self.calib_result = None
            self._start_move(S.CALIBRATING, poses[0])
        else:
            raise Rejected(None, f"{t} 由网络服务处理")
        return None

    def _start(self, start_at: float | None = None) -> str | None:
        self._need_state(S.HOLD)
        if self.start_at is not None:
            raise Rejected(ErrorCode.BAD_STATE, "已经在等定时开始")
        if self.traj is None:
            raise Rejected(ErrorCode.UNKNOWN_TRAJ, "还没有上传轨迹")
        cam = self.traj.camera
        if (self.traj.robot_config_version != self.config.version
                or cam.name != self.camera.name or cam.version != self.camera.version):
            raise Rejected(ErrorCode.VERSION_MISMATCH, "配置或相机已经变了，请重新编排、上传")
        q0 = np.asarray(self.traj.q[0])
        # Compare the hold target, not the measured angles: playback continues from the command,
        # and a payload can keep the measured angles off by more than the tolerance (data doc 5).
        if np.max(np.abs(self.hold_q - q0)) <= self.config.start_tolerance:
            if self._uploaded_path is None:
                raise Rejected(ErrorCode.UNKNOWN_TRAJ, "请重新上传以准备回放样条")
            if start_at is not None:
                now = time.time()
                if not now <= start_at <= now + MAX_START_AHEAD:
                    raise Rejected(ErrorCode.BAD_START_TIME,
                                   f"开始时刻要在 0–{MAX_START_AHEAD:g} 秒以后（差 {start_at - now:+.3f} 秒）")
                self.start_at = start_at
                return None
            self._begin_playback()
            return None
        if start_at is not None:
            raise Rejected(ErrorCode.BAD_STATE, "还没到起点，先移到起点")
        self._start_move(S.MOVING_TO_START, q0)
        return "先低速移到起点，到达后再点开始"

    def _begin_playback(self) -> None:
        self.start_at = None
        self._rate_job = None
        self.playback = Playback(self.traj.q, self.traj.dt, self.period, self._uploaded_path)
        self._set_state(S.RUNNING)

    def _start_move(self, state: S, target) -> None:
        self.motion.reset(self.hold_q)
        self.motion.set_limits(*scaled_limits(self.config, self.config.move_to_start_scale))
        self.move_target = np.asarray(target, dtype=float)
        self.braking = False
        self._set_state(state)

    def _abort_playback(self) -> None:
        self._rate_job = None
        pb = self.playback
        if pb is None or (pb.rate < 1e-9 and not pb.ramping()):
            self._hold(self.q_cmd)
            return
        # still moving: let Ruckig brake from the current velocity, then hold
        ddq = np.zeros(self.n)
        if len(pb.history) == 3:
            h = np.array(pb.history)
            ddq = (h[2] - 2 * h[1] + h[0]) / self.period**2
        self.motion.reset(self.q_cmd, self.dq_cmd, ddq)
        self.motion.set_limits(*scaled_limits(self.config, 1.0))
        self.braking = True

    # ── control loop ────────────────────────────────────────────────────

    def _run(self) -> None:
        next_t = time.monotonic()
        report_t, reported = next_t + 10.0, 0
        while not self._stop.is_set():
            if time.monotonic() > report_t:
                if self.overruns > reported:
                    log.warning("最近 10 s 有 %d 个控制周期没按时跑完", self.overruns - reported)
                if self.timing and self.overruns > reported:  # quiet unless some cycle was late
                    parts = "，".join(f"{k} 平均 {v[0] / v[2] * 1000:.2f} 最慢 {v[1] * 1000:.2f}"
                                     for k, v in self.timing.items())
                    worst, seg = self._worst
                    log.info("周期分段（ms）%s；最慢一个周期 %.2f：%s", parts, worst * 1000,
                             "，".join(f"{k} {t * 1000:.2f}" for k, t in seg.items()))
                self.timing, self._worst = {}, (0.0, {})
                report_t, reported = report_t + 10.0, self.overruns
            t_lock = time.monotonic()
            with self.lock:
                self._seg = {"等锁": time.monotonic() - t_lock}
                try:
                    self._cycle()
                except Exception as e:
                    if self.state != S.FAULT:  # log once, not every cycle
                        log.exception("控制周期出错")
                        self._enter_fault(ErrorCode.MOTOR_FAULT, f"执行器出错：{e}")
                total = time.monotonic() - t_lock
                self._seg["合计"] = total
                for k, t in self._seg.items():
                    v = self.timing.setdefault(k, [0.0, 0.0, 0])
                    v[0] += t; v[1] = max(v[1], t); v[2] += 1
                if total > self._worst[0]:
                    self._worst = (total, dict(self._seg))
            next_t += self.period
            delay = next_t - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                self.overruns += 1
                if delay < -0.1:
                    next_t = time.monotonic()

    def _cycle(self) -> None:
        self._watch_owner()  # first: a driver that is absent or cannot be read must not lock control
        if self.state == S.DISCONNECTED:
            return
        t0 = time.monotonic()
        js = self.driver.read()
        self._seg["读状态"] = time.monotonic() - t0
        self.q_meas = np.asarray(js.q)
        now = time.monotonic()
        self.recent.append((now, self.q_meas))
        while now - self.recent[0][0] > SETTLE_TIME:
            self.recent.popleft()
        self.tau_meas = np.asarray(js.tau)
        self.cam_se3 = self.arm.camera_se3(self.q_meas, self.camera)
        if js.errors and self.state not in (S.DISABLED, S.FAULT):
            code = ErrorCode.POWER_LOSS if self.driver.power_lost() else ErrorCode.MOTOR_FAULT
            self._enter_fault(code, "；".join(js.errors))
        elif (js.errors and self.state == S.FAULT and self.fault.code != ErrorCode.POWER_LOSS
                and self.driver.power_lost()):
            self._enter_fault(ErrorCode.POWER_LOSS, "；".join(js.errors))  # acknowledging it has to disable
        self._watch_settle()  # after this cycle's reading and errors

        self.dq_cmd = np.zeros(self.n)
        t1 = time.monotonic()
        self._seg["杂项"] = t1 - t0 - self._seg["读状态"]
        cmd = getattr(self, f"_cycle_{self.state.value.lower()}")()
        t2 = time.monotonic()
        self._seg["规划/逆解"] = t2 - t1
        if cmd is not None:
            self.driver.send(cmd)
        self._seg["发送"] = time.monotonic() - t2

    def _cycle_disabled(self) -> None:
        self.q_cmd = self.q_meas.copy()

    def _cycle_hold(self) -> JointCommand:
        if self.start_at is not None and time.time() >= self.start_at:
            self._begin_playback()
            return self._cycle_running()
        return self._track(self.hold_q, np.zeros(self.n))

    def _cycle_gravity_comp(self) -> JointCommand:
        self.q_cmd = self.q_meas.copy()
        return JointCommand(q=None, dq=None, tau=self.arm.gravity_torque(self.q_meas, self.camera))

    def _cycle_teleop(self) -> JointCommand:
        cmd = self.teleop_cmd
        recent = cmd is not None and time.monotonic() - self.teleop_recv <= self.config.teleop_timeout
        fresh = recent and cmd.deadman
        m = self.motion
        lost, self.teleop_lost = self.teleop_lost, False
        # a stop for a timeout, a lost control channel or released control is locked: it runs to
        # rest, a quick reconnect or a late packet cannot undo it
        if lost or self._teleop_last is None or self._teleop_tick % TELEOP_EVERY == 0:
            dq, ready = self.teleop_ctl.joint_velocity(m.q, m.dq, cmd if fresh else None, ddq=m.ddq,
                                                       lost=lost, locked=not recent)
            self._teleop_last, self._teleop_tick = (dq, ready), 0
        else:
            dq, ready = self._teleop_last  # held for the rest of the planning period
        self._teleop_tick += 1
        if ready:  # cartesian modes: the IK already limited speed and acceleration
            q_min, q_max = np.asarray(self.config.q_min), np.asarray(self.config.q_max)
            q = m.q + dq * self.period
            dq = np.where((q < q_min) | (q > q_max), 0.0, dq)  # never step past a joint limit
            m.reset(np.clip(q, q_min, q_max), dq, (dq - m.dq) / self.period)
        else:  # joint mode: Ruckig, and brake before the joint limits
            _, a, j = scaled_limits(self.config, self.config.teleop_v_scale)
            dq = brake_for_limits(m.q, dq, m.dq, np.asarray(self.config.q_min), np.asarray(self.config.q_max), a, j)
            m.step_velocity(dq)
        if not fresh and m.stopped() and self.teleop_ctl.idle():
            self.teleop_cmd = None
            self._hold(m.q)
        return self._track(m.q, m.dq)

    def _cycle_moving_to_start(self) -> JointCommand:
        return self._cycle_p2p()

    def _cycle_moving_to_pose(self) -> JointCommand:
        return self._cycle_p2p()

    def _cycle_parking(self) -> JointCommand:
        return self._cycle_p2p()

    def _cycle_calibrating(self) -> JointCommand:
        """Move to each calibration pose, settle, sample the torques; then fit and go back to rest."""
        c, m = self.calib, self.motion
        if self.braking or c is None:  # pause, abort or owner gone: stop, hold, drop samples and candidate
            m.step_velocity(np.zeros(self.n))
            if m.stopped():
                self.calib = None
                self._drop_candidate("回停放位途中停下")
                self._hold(m.q)
            return self._track(m.q, m.dq)
        now = time.monotonic()
        if c["phase"] in ("move", "return"):
            if not m.step_to(self.move_target):
                return self._track(m.q, m.dq)
            if c["phase"] == "return":  # back at rest: save and take the new camera, then hold
                self._apply_candidate()
                self.calib = None
                self._hold(self.move_target)
                return self._track(self.hold_q, np.zeros(self.n))
            c["phase"], c["t"] = "settle", now
        if c["phase"] == "settle" and now - c["t"] >= CALIB_SETTLE:
            c["phase"], c["t"], c["q"], c["tau"] = "sample", now, [], []
        if c["phase"] == "sample":
            c["q"].append(self.q_meas.copy())
            c["tau"].append(self.tau_meas.copy())
            if now - c["t"] >= CALIB_SAMPLE:
                c["samples"].append({"q": np.mean(c["q"], axis=0).tolist(), "tau": np.mean(c["tau"], axis=0).tolist()})
                c["i"] += 1
                if c["i"] < len(c["poses"]):
                    self.move_target, c["phase"] = c["poses"][c["i"]], "move"
                else:
                    self._finish_calibration()
                    self.move_target, c["phase"] = np.asarray(self.config.parking_q, dtype=float), "return"
        if c["phase"] == "return":  # the cycle that turns back to rest: the smoother's output, never the target
            return self._track(m.q, m.dq)
        return self._track(self.move_target if c["phase"] != "move" else m.q, np.zeros(self.n))

    def _finish_calibration(self) -> None:
        samples = self.calib["samples"]
        qs, taus = [s["q"] for s in samples], [s["tau"] for s in samples]
        for s in samples:
            s["tau_arm_model"] = self.arm.arm_gravity_torque(s["q"])
        mass, com, rms = self.arm.fit_payload(qs, taus)
        cam = self.camera
        why = ""
        if cam.name != NO_CAMERA:
            if mass <= 0 or mass > CALIB_MAX_MASS:
                why = f"算出的重量 {mass:.3f} kg 不合理（应在 0–{CALIB_MAX_MASS} kg）"
            elif rms > CALIB_MAX_RMS:
                why = f"拟合残差 {rms:.2f} N·m 太大（上限 {CALIB_MAX_RMS}）"
            elif cam.mass_measured and abs(mass - cam.mass_measured) > CALIB_MASS_TOL * cam.mass_measured:
                why = f"算出 {mass:.3f} kg，和电子秤的 {cam.mass_measured:.3f} kg 相差超过 20%"
        ok = not why
        candidate = ok and cam.name != NO_CAMERA
        status = "candidate" if candidate else ("measured only" if cam.name == NO_CAMERA else "failed")
        log_path = self.on_payload(cam.name, samples, mass, com, rms, status) if self.on_payload else None
        if cam.name == NO_CAMERA:
            message = f"无相机：只测量，没有保存（拟合出 {mass:.3f} kg，残差 {rms:.2f} N·m）"
        elif ok:
            message = f"拟合完成，回到停放姿态后保存：{mass:.3f} kg，残差 {rms:.2f} N·m"
            self.candidate = {"camera": cam.name, "mass": mass, "com": com, "rms": rms, "log": log_path}
        else:
            message = f"校准失败，结果没有保存：{why}"
        log.info("负载校准 %s：%s", cam.name, message)
        self.calib_result = CalibResult(camera=cam.name, ok=ok, message=message, mass=mass, com=com, rms=rms)

    def _apply_candidate(self) -> None:
        """Back at rest after a calibration: save the candidate (version + 1), take it, then report success."""
        c, self.candidate = self.candidate, None
        if c is None:
            return
        if c["camera"] != self.camera.name:  # not this camera any more: never apply it
            self.candidate = c
            self._drop_candidate("挂载的相机已经换了")
            return
        try:
            if self.save_payload is None:
                raise RuntimeError("没有保存回调")
            profile = self.save_payload(c["camera"], c["mass"], c["com"])
            self._apply_config(self.config, profile)
        except Exception as e:
            log.error("负载校准结果保存或换上失败：%s", e)
            self._note(c, f"failed to apply: {e}")
            self.calib_result = CalibResult(camera=c["camera"], ok=False, message=f"校准结果保存或换上失败：{e}",
                                            mass=c["mass"], com=c["com"], rms=c["rms"])
            return
        self._note(c, "applied")
        log.info("负载校准 %s：已保存并换上", c["camera"])
        self.calib_result = CalibResult(camera=c["camera"], ok=True,
                                        message=f"校准成功：{c['mass']:.3f} kg，残差 {c['rms']:.2f} N·m",
                                        mass=c["mass"], com=c["com"], rms=c["rms"])

    def _drop_candidate(self, why: str) -> None:
        """Calibration left before arriving back at rest: the old camera profile stays."""
        c, self.candidate = self.candidate, None
        if c is None:
            return
        log.info("负载校准 %s：%s，结果没有套用", c["camera"], why)
        self._note(c, f"dropped: {why}")
        self.calib_result = CalibResult(camera=c["camera"], ok=False, message=f"{why}，结果没有套用",
                                        mass=c["mass"], com=c["com"], rms=c["rms"])

    def _note(self, c: dict, status: str) -> None:
        if self.note_payload and c.get("log"):
            try:
                self.note_payload(c["log"], status)
            except Exception as e:  # the log is only a record; never let it break the control loop
                log.warning("写校准日志失败：%s", e)

    def _cycle_p2p(self) -> JointCommand | None:
        m = self.motion
        if self.braking:
            m.step_velocity(np.zeros(self.n))
            if m.stopped():
                self._hold(m.q)
            return self._track(m.q, m.dq)
        if m.step_to(self.move_target):
            if self.state == S.PARKING:
                self.driver.disable()
                self._set_state(S.DISABLED)
                return None
            self._hold(self.move_target)  # MOVING_TO_START: wait for a second start
        return self._track(m.q, m.dq)

    def _cycle_running(self) -> JointCommand:
        return self._cycle_playback()

    def _cycle_paused(self) -> JointCommand:
        return self._cycle_playback()

    def _cycle_playback(self) -> JointCommand:
        if self.braking:
            m = self.motion
            m.step_velocity(np.zeros(self.n))
            if m.stopped():
                self._hold(m.q)
            return self._track(m.q, m.dq)
        self._apply_scheduled_rate()
        if self.state == S.FAULT:
            return self._cycle_fault()
        q, dq, end = self.playback.step()
        if end:
            self._hold(q)
            log.info("轨迹执行完毕")
        return self._track(q, dq)

    def _cycle_fault(self) -> JointCommand:
        return self._track(self.hold_q, np.zeros(self.n))  # keep holding while the motors can

    def _track(self, q, dq) -> JointCommand:
        self.q_cmd = np.asarray(q, dtype=float).copy()
        self.dq_cmd = np.asarray(dq, dtype=float).copy()
        return JointCommand(q=self.q_cmd.tolist(), dq=self.dq_cmd.tolist(),
                            tau=self.arm.gravity_torque(self.q_cmd, self.camera))

    def _watch_owner(self) -> None:
        if self.owner is None or self.owner_lost_at is None:
            return
        gone = time.monotonic() - self.owner_lost_at
        if self.state == S.TELEOP:
            self.teleop_cmd = None  # slow down to HOLD right away
        if gone > self.config.disconnect_pause_timeout:
            if self.state == S.RUNNING:
                self._queue_rate(0.0)
            elif self.state in P2P_STATES and not self.braking:
                self.braking = True
            elif self.state == S.PAUSED and self._rate_job is not None and self._rate_job["target"] == 1:
                self._queue_rate(0.0)  # a resume that has not been installed yet: cancel it
        if gone > self.config.owner_release_timeout:
            if self.state == S.GRAVITY_COMP and np.all(np.isfinite(self.q_meas)):
                self._hold(self.q_meas)  # hand guiding never stops by itself; released once still
            # with an invalid reading it stays in hand guiding and keeps control: nothing proves it still
            # States with no motion to prove over. The others are released after reading: _watch_settle
            if self.state in (S.DISABLED, S.DISCONNECTED, S.FAULT) and self._releasable():
                self._release_lost(gone)

    # ── helpers ─────────────────────────────────────────────────────────

    def _motion_over(self) -> bool:
        """No commanded motion. PAUSED is entered when the slow-down starts, not when it ends."""
        if self.gripper_busy:
            return False
        if self.state == S.HOLD:
            return True
        pb = self.playback
        return (self.state == S.PAUSED and not self.braking and self._rate_job is None
                and pb is not None and pb.rate < 1e-9 and not pb.ramping())

    def _releasable(self) -> bool:
        if self.gripper_busy:
            return False
        now = time.monotonic()
        if self.state in (S.DISABLED, S.DISCONNECTED):
            return True
        if self.state == S.FAULT:  # the readings cannot be trusted, and someone must be able to take over
            return now - self.state_since >= SETTLE_TIME
        return self._motion_over() and self._unsettled() is None

    def _unsettled(self) -> str | None:
        """Why the readings of the last SETTLE_TIME do not prove the arm still. None: they do."""
        now = time.monotonic()
        if now - self.settle_from < SETTLE_TIME:
            return "刚停下"
        window = [(t, q) for t, q in self.recent if now - t <= SETTLE_TIME]
        times = [now - SETTLE_TIME, *(t for t, _ in window), now]
        if np.max(np.diff(times)) > SETTLE_GAP:
            return "读数有缺口"
        angles = np.array([q for _, q in window])
        if not np.all(np.isfinite(angles)):
            return "读数无效"
        if np.max(np.ptp(angles, axis=0)) > SETTLE_TOL:
            return "还在晃"
        return None

    def _watch_settle(self) -> None:
        if self.owner is None or self.owner_lost_at is None or not self._motion_over():
            return
        now = time.monotonic()
        gone = now - self.owner_lost_at
        if gone <= self.config.owner_release_timeout:
            return
        why = self._unsettled()
        if why is None:
            self._release_lost(gone)
        elif gone > self.config.owner_release_timeout + SETTLE_GIVE_UP and now - self.settle_from >= SETTLE_TIME:
            # not locked for good: another page can take over, but has to acknowledge the fault first
            self._enter_fault(ErrorCode.MOTOR_FAULT, f"持有者断线后一直没能确认停稳（{why}）")

    def _release_lost(self, gone: float) -> None:
        log.warning("持有者断线 %.1f s，释放控制权（%s）", gone, self.state.value)
        self.owner = self.owner_lost_at = None

    def _release_refused(self) -> Rejected:
        if self.state == S.GRAVITY_COMP:
            why = "手推中不能释放，先关掉手推"
        elif self.state == S.FAULT:
            why = f"刚进故障，等 {SETTLE_TIME} 秒再释放"
        elif self.state in (S.HOLD, S.PAUSED):
            why = "还没停稳，等停稳再释放"
        else:
            why = "机械臂在动，不能释放：先停下，停稳再释放"
        return Rejected(ErrorCode.BAD_STATE, why)

    def _queue_rate(self, target):
        """Called with control lock held; coalesce repeated requests, no calculation."""
        pb = self.playback
        if pb is None or self.braking:
            raise Rejected(ErrorCode.BAD_STATE, "没有可切换的回放")
        if target == 1 and (pb.rate != 0 or pb.ramping()):
            raise Rejected(ErrorCode.BAD_STATE, "还在减速，停稳后再继续")
        if self._rate_job is not None:
            if self._rate_job['target'] == target:
                return
            # Pause cancels a resume that has not been installed; no new motion.
            if target == 0 and pb.rate == 0 and not pb.ramping():
                self._rate_job = None
                return
            raise Rejected(ErrorCode.BAD_STATE, "倍率切换尚未完成")
        self._rate_job = {'playback': pb, 'config': self.config, 'target': target,
                          'ahead': 8, 'ready': False, 'serial': object()}
        self._rate_wake.set()

    def _rate_worker(self):
        while not self._stop.is_set():
            self._rate_wake.wait()
            self._rate_wake.clear()
            while not self._stop.is_set():
                with self.lock:
                    job = self._rate_job
                    if job is None or job['ready']:
                        break
                    if job['playback'] is not self.playback or job['config'] is not self.config:
                        self._rate_job = None
                        break
                    snapshot = self.playback.snapshot()
                    switch_tick = snapshot.tick + job['ahead']
                started = time.perf_counter()
                try:
                    future = snapshot.forecast(job['ahead'])
                    plan = future.generate(job['target'], job['config']) if future.s < future.duration else None
                    failure = future.diagnostic
                except Exception as exc:
                    plan, failure = None, {'exception': str(exc)}
                elapsed = time.perf_counter() - started
                # Background diagnostics only; no log I/O under the control lock.
                log.info("倍率候选 build_ms=%.6f replans=%d overruns=%d",
                         elapsed * 1000, self.rate_replans, self.overruns)
                with self.lock:
                    self.rate_build_seconds.append(elapsed)
                    self.rate_build_seconds = self.rate_build_seconds[-2048:]
                    if self._rate_job is not job or self.playback is not job['playback']:
                        continue  # superseded, aborted, faulted or endpoint reached
                    if self.playback.tick >= switch_tick:
                        self.rate_replans += 1
                        job['ahead'] = max(job['ahead'] + 4, math.ceil(elapsed/self.period) + 4)
                        continue
                    job.update(ready=True, tick=switch_tick, plan=plan, failure=failure)
                    break

    def _apply_scheduled_rate(self):
        """Control loop: install a prepared plan at exactly the selected tick."""
        job = self._rate_job
        if job is None or not job['ready']:
            return
        if job['playback'] is not self.playback or job['config'] is not self.config:
            self._rate_job = None
            return
        if self.playback.tick < job['tick']:
            return
        if self.playback.tick > job['tick']:
            job['ready'] = False
            self.rate_replans += 1
            self._rate_wake.set()
            return
        self._rate_job = None
        if job['plan'] is None:
            log.error("全局保守暂停/继续曲线也验证失败：%s", job['failure'])
            self._enter_fault(ErrorCode.MOTOR_FAULT, "倍率曲线两级验证失败")
            return
        self.playback.install(job['plan'])
        self._set_state(S.PAUSED if job['target'] == 0 else S.RUNNING)

    def _apply_config(self, config: RobotConfig, camera: CameraProfile) -> None:
        if len(config.joint_names) != self.n:
            raise Rejected(ErrorCode.VERSION_MISMATCH, "关节数已改变，请重新启动服务")
        old = getattr(self, "config", None)
        model = lambda c: (c.joint_names, c.urdf, c.mjcf, c.real_driver)
        if old is not None and model(config) != model(old):
            raise Rejected(ErrorCode.VERSION_MISMATCH, "机械臂模型或驱动已改变，请重新启动服务")
        # build everything first, so a broken config leaves the executor unchanged
        period = 1.0 / config.sample_rate
        arm = ArmModel(config)  # control loop only
        teleop_ctl = Teleop(config, camera, period * TELEOP_EVERY)
        motion = JointMotion(period, len(config.joint_names))
        motion.reset(getattr(self, "q_cmd", np.zeros(self.n)))
        self.config, self.camera, self.period = config, camera, period
        self.arm, self.teleop_ctl, self.motion = arm, teleop_ctl, motion
        self._restart_settle()  # a new payload changes the torque

    def _drop_teleop(self) -> None:
        """The owner's control channel is gone or control was released: drop the input, and a
        running teleop stops, locked (it runs to rest, later packets cannot undo it)."""
        self.teleop_cmd = None
        if self.state == S.TELEOP:
            self.teleop_lost = True

    def _hold(self, q) -> None:
        self.start_at = None
        self._teleop_last, self._teleop_tick = None, 0
        self.teleop_lost = False
        self._rate_job = None
        self.hold_q = np.asarray(q, dtype=float).copy()
        self.motion.reset(self.hold_q)
        self.braking = False
        self.playback = None
        self._set_state(S.HOLD)

    def _need_valid_reading(self, then: str) -> None:
        """A reading that is not a number never becomes a hold target."""
        if not np.all(np.isfinite(self.q_meas)):
            raise Rejected(ErrorCode.BAD_STATE, f"关节读数无效，{then}")

    def _enter_fault(self, code: ErrorCode, message: str) -> None:
        self._rate_job = None
        log.error("故障 %s：%s", code, message)
        self.calib = None
        self._drop_candidate("出了故障")
        self.fault = Fault(code=code, message=message)
        # hold where the arm reads; a reading that is not a number never becomes a target: keep the last one
        valid = np.all(np.isfinite(self.q_meas))
        self.hold_q = (self.q_meas if valid else self.q_cmd).copy()
        self.braking = False
        self.playback = None
        self._set_state(S.FAULT)

    def _set_state(self, state: S) -> None:
        if state != self.state:
            log.info("状态 %s → %s", self.state.value, state.value)
            self.state = state
            self.state_since = time.monotonic()
            if state != S.RUNNING:
                self.start_at = None
            self._restart_settle()

    def _need_page(self, page) -> None:
        """page: the connection the command came in on. Checked under the lock, when the command is committed."""
        if page.closed:
            raise Rejected(ErrorCode.NOT_OWNER, "连接已经断开或被新页面接管，这条命令不执行")

    def _need_owner(self, client_id: str, page) -> None:
        self._need_page(page)
        if client_id != self.owner:
            raise Rejected(ErrorCode.NOT_OWNER, "没有控制权，先获取控制权")
        if self.gripper_busy:
            raise Rejected(ErrorCode.BAD_STATE, "正在发送夹爪指令，请稍候")

    def _restart_settle(self) -> None:
        self.settle_from = time.monotonic()
        self.recent.clear()  # only samples from after the change count

    def _need_state(self, *states: S) -> None:
        if self.state not in states:
            raise self._bad_state()

    def _bad_state(self) -> Rejected:
        return Rejected(ErrorCode.BAD_STATE, f"当前状态 {self.state.value} 不能执行这个操作")

    @staticmethod
    def _zero_pose() -> Pose:
        return Pose(pos=[0.0, 0.0, 0.0], quat={"w": 1.0, "x": 0.0, "y": 0.0, "z": 0.0})
