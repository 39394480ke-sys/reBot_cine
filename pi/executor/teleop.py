"""Teleop: turns the latest TeleopCmd into a desired joint velocity, once per control cycle.

- joint: each axis drives one joint.
- cartesian: axes 0-2 move the camera optical centre, axes 3-5 rotate it, in the base or
  camera frame.
- target_lock: the camera keeps looking at target_pos; axes 0-3 change radius, azimuth,
  elevation and roll around it.

The stick values are smoothed first (Ruckig on the active mode axes), so all joints move together and
the camera path keeps its direction while speeding up and slowing down.

Stopping in the cartesian modes, whatever the reason (deadman False, timeout, control channel
lost or released):
- smooth when it can: all joint velocities are scaled down together by one factor that goes
  from 1 to 0 along a jerk-limited Ruckig curve, so the joints keep the direction they were
  moving in. It is only used when no joint would pass its speed limit, the whole stop stays
  inside the limit margin, it is planned within SMOOTH_MAX and its first step changes the
  acceleration no more than the brake below would. (Ramping the sticks down through the IK
  instead hits the acceleration limit of some joints, falls behind and overshoots back;
  Ruckig on each joint stops smoothly but turns the camera a little.)
- otherwise the brake as before: the same scaling, but straight down at the acceleration
  limit. Once started, a brake runs until the joints are at rest, whatever comes in meanwhile.
A smooth stop after deadman False is not locked: pressing the same mode again carries on from
where the camera is; another mode or frame waits until it has stopped. After a timeout, a lost
control channel or released control the stop is locked and runs to rest, so a quick reconnect
or a late packet cannot undo it (a running stop becomes locked too). Once the curve is over,
a smooth stop also waits until velocity and acceleration are at rest before it takes input.
In joint mode a timeout, a lost or released control channel stops through Ruckig as before,
but locked until at rest; a plain release in joint mode is unchanged.

The cartesian modes keep a commanded camera pose that the sticks move; the arm follows it
with the differential IK from Rebot/teleop (mink with the daqp solver): a frame task on tool0
with gain period / TRACK_TAU, a weak posture task, and a joint velocity box that holds the
teleop speed and acceleration limits and brakes each joint in time to stop LIMIT_MARGIN short
of its RobotConfig limit. With the acceleration limit inside
the IK, all joints stay coordinated even when some of them are at their limit, so the
executor uses this velocity directly (joint mode goes through Ruckig instead).
Because the commanded pose is absolute, small errors never add up; it may lead the camera
by at most MAX_LEAD, so it cannot run away when the arm cannot follow.
"""

from __future__ import annotations

import logging

import mink
import mujoco
from mink.limits import Constraint, Limit
import numpy as np
import pinocchio as pin
from ruckig import ControlInterface, InputParameter, Result, Ruckig, Trajectory

from shared.contracts import CameraProfile, RobotConfig, TeleopCmd
from shared.validation import ROBOT_DIR, ArmModel, pose_to_se3

from .motion import LIMIT_MARGIN, STOP_VEL, JointMotion, scaled_limits

log = logging.getLogger("teleop")

TOOL0_SITE = "tool0"

LIN_SPEED = 0.10  # m/s at full stick, before speed_scale
ANG_SPEED = 0.6  # rad/s at full stick, before speed_scale
AXES_ACC = 2.0  # 1/s², stick smoothing: full stick is reached in about 0.6 s
AXES_JERK = 10.0  # 1/s³
TRACK_TAU = 0.1  # s, the camera closes the gap to the commanded pose with this time constant
MAX_LEAD_POS = 0.03  # m, the commanded pose leads the camera by at most this
MAX_LEAD_ROT = 0.15  # rad
MIN_RADIUS = 0.05  # m, target_lock never gets closer to the target than this
MAX_ELEVATION = 1.4  # rad, target_lock stays away from straight above / below
SMOOTH_MAX = 2.0  # s, a smooth stop planned longer than this is not used (old brake instead)

# IK weights, adapted from Rebot/teleop/config.yaml. Position is weighted up: when the arm
# cannot do both, the camera keeps its place and aims a little off, instead of wandering.
# The posture task targets the current joints, so it only damps motion near singularities
# instead of pulling the arm back.
POSITION_COST = 4.0
ORIENTATION_COST = 1.0
POSTURE_COST = 0.01
LM_DAMPING = 1.0
SOLVER_DAMPING = 1e-3

UP = np.array([0.0, 0.0, 1.0])


class Teleop:
    def __init__(self, config: RobotConfig, camera: CameraProfile, period: float):
        self.n = len(config.joint_names)
        self.period = period
        self.arm = ArmModel(config)
        self.camera = camera
        self.cam_to_tool0 = pose_to_se3(camera.tool0_to_camera).inverse()
        self.v_max, self.a_max, self.j_max = scaled_limits(config, config.teleop_v_scale)

        model = mujoco.MjModel.from_xml_path(str(ROBOT_DIR / config.mjcf))
        if model.nq != self.n or model.nv != self.n:
            raise ValueError("teleop model joints do not match RobotConfig")
        model.jnt_range[:] = np.column_stack([config.q_min, config.q_max])  # RobotConfig limits win
        self.ik = mink.Configuration(model)
        self.frame_task = mink.FrameTask(
            frame_name=TOOL0_SITE, frame_type="site", position_cost=POSITION_COST,
            orientation_cost=ORIENTATION_COST, lm_damping=LM_DAMPING, gain=min(1.0, period / TRACK_TAU))
        self.posture_task = mink.PostureTask(model, cost=POSTURE_COST)
        self.tasks = [self.frame_task, self.posture_task]
        self.q_lo = np.asarray(config.q_min) + LIMIT_MARGIN + 1e-4
        self.q_hi = np.asarray(config.q_max) - LIMIT_MARGIN - 1e-4
        self.speed_box = _VelocityBox()
        self.limits = [self.speed_box]
        self._set_sticks(self.n)
        self.begin(np.zeros(self.n))

    def _set_sticks(self, n):
        self.sticks = JointMotion(self.period, n)
        self.sticks.set_limits(np.ones(n), np.full(n, AXES_ACC), np.full(n, AXES_JERK))
        self.sticks.reset(np.zeros(n))

    def begin(self, q) -> None:
        """Teleop starts at q, at rest."""
        self.sticks.reset(np.zeros(self.sticks.n))
        self.mode_key: tuple | None = None
        self.cmd: TeleopCmd | None = None  # last command of the current mode
        self.goal: pin.SE3 | None = None  # commanded camera pose (cartesian)
        self.orbit: np.ndarray | None = None  # commanded radius, azimuth, elevation, roll (target_lock)
        self.orbit_target: np.ndarray | None = None
        self._ik_failed = False
        self.stopping: str | None = None  # None, "smooth", "brake" or "joint_brake"
        self._smooth: tuple | None = None  # smooth stop: (velocities when it began, scale curve, cycles)
        self._locked = False  # the smooth stop runs to rest, input cannot carry on

    def idle(self) -> bool:
        """The smoothed sticks are back at rest and no stop is running."""
        return self.sticks.stopped() and self.stopping is None

    def joint_velocity(self, q, dq, cmd: TeleopCmd | None, ddq=None, lost: bool = False,
                       locked: bool = False) -> tuple[np.ndarray, bool]:
        """Joint velocity for the next period, at commanded position q, velocity dq and
        acceleration ddq.

        cmd None: slow down to a stop, smoothly when it can, else brake.
        locked True (timeout, control channel lost or released): the stop runs to rest
        whatever comes in. lost True: the control channel was lost or released this cycle.
        The flag says whether the velocity is ready to use as it is (cartesian modes,
        acceleration already limited) or should go through Ruckig (joint).
        """
        q = np.asarray(q, dtype=float)
        dq = np.asarray(dq, dtype=float)
        ddq = np.zeros(self.n) if ddq is None else np.asarray(ddq, dtype=float)
        at_rest = bool(np.all(np.abs(dq) < STOP_VEL) and np.all(np.abs(ddq) < 1e-3))
        if lost:
            cmd, locked = None, True  # a packet in the same cycle (new owner, reconnect) cannot skip the stop
        if locked and self.cmd is not None and self.cmd.mode == "joint" and self.stopping != "joint_brake":
            self.stopping = "joint_brake"  # joint mode stops as it always did, through Ruckig, but locked
        if self.stopping == "joint_brake":
            # the sticks have one axis per joint here: they were sized when joint mode took over
            self.sticks.step_velocity(np.zeros(self.sticks.n))
            if not (at_rest and self.sticks.stopped()):
                return self.sticks.dq * self.v_max, False  # runs to the end, input ignored
            self.stopping = None
        if self.stopping == "brake":
            if not at_rest:
                return self._brake(dq), True  # a brake always runs to the end
            self.stopping = None  # at rest: new input may start again from here
        key = None if cmd is None else (cmd.mode, cmd.frame if cmd.mode == "cartesian" else None)
        if self.stopping == "smooth":
            self._locked = self._locked or locked  # a timeout or a lost link locks a running stop
            if self._smooth is None:  # the curve is over: hold still until at rest, like the brake
                if not at_rest:
                    return np.zeros(self.n), True
                self.stopping, self._locked = None, False
            elif cmd is not None and key == self.mode_key and not self._locked:
                self.stopping, self._smooth = None, None  # pressed again: carry on from here
            else:
                return self._smooth_step(), True  # runs on; another mode waits until it is over
        target = np.zeros(self.sticks.n)
        if cmd is not None:
            if self.mode_key is None or (key != self.mode_key and self.sticks.stopped()):
                n = self.n if cmd.mode == "joint" else 6
                # Keep the old axes until stopped; only then resize and reset.
                if self.sticks.n != n:
                    self._set_sticks(n)
                self.mode_key = key  # a new mode only takes over from rest
                self.goal = self.orbit = None
            if key == self.mode_key:
                self.cmd = cmd
                target = np.asarray(cmd.axes, dtype=float) * cmd.speed_scale
        c = self.cmd
        if cmd is None and c is not None and c.mode != "joint":
            if self._start_smooth(q, dq, ddq):
                self._locked = locked
                return self._smooth_step(), True
            return self._start_brake(dq, ddq), True
        self.sticks.step_velocity(target)
        axes = self.sticks.dq
        if c is None or c.mode == "joint":
            return (np.zeros(self.n) if c is None else axes * self.v_max), False
        a = self.a_max * 0.97  # 3% margin for the QP solver's tolerance
        lo_acc, hi_acc = dq - a * self.period, dq + a * self.period
        # fast enough to stop before the limit margin, no faster
        brake_up = np.sqrt(2 * a * np.maximum(self.q_hi - q, 0.0))
        brake_down = np.sqrt(2 * a * np.maximum(q - self.q_lo, 0.0))
        hi = np.minimum.reduce([self.v_max, hi_acc, brake_up])
        lo = np.maximum.reduce([-self.v_max, lo_acc, -brake_down])
        hi, lo = np.maximum(hi, lo_acc), np.minimum(lo, hi_acc)  # braking is limited by the acceleration too
        slow_down = np.clip(np.zeros(self.n), lo, hi)
        cam = self.arm.camera_se3(q, self.camera)
        if c.mode == "cartesian":
            goal = self._cartesian_goal(cam, axes, c.frame)
        else:
            goal = self._orbit_goal(cam, axes, np.asarray(c.target_pos, dtype=float)) if c.target_pos else None
            if goal is None:
                return slow_down, True
        self.speed_box.lo, self.speed_box.hi = lo, hi
        v = self._ik_velocity(q, goal)
        return (slow_down if v is None else v), True

    def _start_smooth(self, q, dq, ddq) -> bool:
        """Plan the common scale factor 1 -> 0 for a stop. Its acceleration and jerk
        limits keep every moving joint within the teleop limits; it starts from the current
        acceleration along dq (the part across dq is dropped, at most one step). False when it
        would take a joint past its speed limit or out of the limit margin: brake instead."""
        speed = np.abs(dq)
        moving = speed > STOP_VEL
        if not moving.any():
            return False  # nothing left to slow down
        acc = float(np.min(self.a_max[moving] / speed[moving]))
        jerk = float(np.min(self.j_max[moving] / speed[moving]))
        top = float(np.min(self.v_max[moving] / speed[moving]))  # largest allowed scale
        if not (np.all(np.isfinite(dq)) and np.all(np.isfinite(ddq)) and np.isfinite(acc) and np.isfinite(jerk)):
            return False
        acc0 = float(np.clip(np.dot(ddq, dq) / np.dot(dq, dq), -acc, acc))
        plan = self._scale_curve(acc0, acc, jerk)
        if plan is not None and plan[1] > top + 1e-9 and acc0 > 0:
            plan = self._scale_curve(0.0, acc, jerk)  # still speeding up: stop speeding up at once
        if plan is None or plan[1] > top + 1e-9:
            return False
        curve, _, travel, first = plan
        end = q + dq * travel  # the factor never goes below 0, so this is the farthest point
        if np.any(end > self.q_hi) or np.any(end < self.q_lo):
            return False  # not enough room before the limit margin
        # the first step must not jolt more than the old brake would: compare the change of
        # commanded acceleration at the hand-over, joint by joint
        brake_first = self._brake(dq)
        jump_new = np.max(np.abs((dq * first - dq) / self.period - ddq))
        jump_old = np.max(np.abs((brake_first - dq) / self.period - ddq))
        if jump_new > jump_old + 1e-9:
            return False
        self.sticks.reset(np.zeros(self.sticks.n))
        self.goal = self.orbit = None  # new input after the stop starts from where the camera is
        self.stopping, self._smooth = "smooth", (dq.copy(), curve, 0)
        return True

    def _scale_curve(self, acc0, acc, jerk):
        """Jerk-limited factor from 1 down to 0: (curve, its peak, sum of factor × period,
        factor after the first period), or None. Longer than SMOOTH_MAX: None, before sampling."""
        inp = InputParameter(1)
        inp.control_interface = ControlInterface.Velocity
        inp.current_position, inp.current_velocity, inp.current_acceleration = [0.0], [1.0], [acc0]
        inp.target_velocity, inp.target_acceleration = [0.0], [0.0]
        inp.max_velocity, inp.max_acceleration, inp.max_jerk = [1.0], [acc], [jerk]
        curve = Trajectory(1)
        try:
            result = Ruckig(1, self.period).calculate(inp, curve)
        except Exception:
            return None
        if result not in (Result.Working, Result.Finished) or not (0 < curve.duration <= SMOOTH_MAX):
            return None
        n = int(np.ceil(curve.duration / self.period))
        factors = [max(0.0, float(curve.at_time(k * self.period)[1][0])) for k in range(1, n)]
        return curve, max(factors, default=0.0), sum(factors) * self.period, (factors[0] if factors else 0.0)

    def _smooth_step(self) -> np.ndarray:
        dq0, curve, ticks = self._smooth
        ticks += 1
        t = ticks * self.period
        factor = float(curve.at_time(t)[1][0]) if t < curve.duration else 0.0
        if factor <= 0.0:  # the curve is over (its tail can dip just below 0); at rest ends the stop
            self._smooth = None
            return np.zeros(self.n)
        self._smooth = (dq0, curve, ticks)
        return dq0 * factor

    def _start_brake(self, dq, ddq) -> np.ndarray:
        self.sticks.reset(np.zeros(self.sticks.n))
        self._smooth, self._locked = None, False
        self.goal = self.orbit = None  # new input after the brake starts from where the camera is
        if np.all(np.abs(dq) < STOP_VEL) and np.all(np.abs(ddq) < 1e-3):
            self.stopping = None  # already at rest
            return np.zeros(self.n)
        self.stopping = "brake"
        return self._brake(dq)

    def _brake(self, dq) -> np.ndarray:
        """All joints slow down together at the acceleration limit, so the camera keeps its
        direction while stopping."""
        t_stop = float(np.max(np.abs(dq) / self.a_max))
        return dq * max(0.0, 1.0 - self.period / t_stop) if t_stop > self.period else np.zeros(self.n)

    def _limit_lead(self, goal: pin.SE3, cam: pin.SE3) -> pin.SE3:
        """Pull the commanded pose back to within MAX_LEAD of the camera."""
        dp = goal.translation - cam.translation
        n = np.linalg.norm(dp)
        pos = cam.translation + dp * (MAX_LEAD_POS / n) if n > MAX_LEAD_POS else goal.translation
        e = pin.log3(cam.rotation.T @ goal.rotation)
        a = np.linalg.norm(e)
        rot = cam.rotation @ pin.exp3(e * (MAX_LEAD_ROT / a)) if a > MAX_LEAD_ROT else goal.rotation
        return pin.SE3(rot, pos)

    # ── goals: where the camera should be one period from now ─────────────

    def _cartesian_goal(self, cam: pin.SE3, axes, frame: str) -> pin.SE3:
        g = self.goal if self.goal is not None else cam
        v = axes[:3] * LIN_SPEED * self.period
        w = axes[3:] * ANG_SPEED * self.period
        if frame == "camera":
            g = g * pin.exp6(np.concatenate([v, w]))
        else:
            g = pin.SE3(pin.exp3(w) @ g.rotation, g.translation + v)
        self.goal = self._limit_lead(g, cam)
        return self.goal

    def _orbit_goal(self, cam: pin.SE3, axes, target) -> pin.SE3 | None:
        p = cam.translation
        if np.linalg.norm(p - target) < 1e-6:
            return None
        if self.orbit is None or self.orbit_target is None or np.linalg.norm(target - self.orbit_target) > 1e-3:
            self.orbit = _spherical(p, target, _roll(cam.rotation, p, target))  # (re)start from here
            self.orbit_target = target.copy()
        old = self.orbit
        o = old.copy()
        o[0] = max(o[0] + axes[0] * LIN_SPEED * self.period, MIN_RADIUS)
        o[1] += axes[1] * ANG_SPEED * self.period
        o[2] = np.clip(o[2] + axes[2] * ANG_SPEED * self.period, -MAX_ELEVATION, MAX_ELEVATION)
        o[3] += axes[3] * ANG_SPEED * self.period
        pos = _orbit_pos(o, target)
        lead, old_lead = np.linalg.norm(pos - p), np.linalg.norm(_orbit_pos(old, target) - p)
        if lead > MAX_LEAD_POS and lead > old_lead:  # the arm cannot keep up: wait for it
            o, pos = old, _orbit_pos(old, target)
        self.orbit = o
        # aiming at the target is absolute; an aiming error is removed over TRACK_TAU by the IK
        return pin.SE3(_look_at(pos, target, o[3]), pos)

    def _ik_velocity(self, q, cam_goal: pin.SE3) -> np.ndarray | None:
        """Joint velocity towards cam_goal; None when the IK has no solution."""
        tool0 = cam_goal * self.cam_to_tool0
        self.frame_task.set_target(mink.SE3.from_rotation_and_translation(
            mink.SO3.from_matrix(tool0.rotation), tool0.translation))
        q = np.asarray(q, dtype=float)
        self.ik.update(q=q)
        self.posture_task.set_target(q)
        try:
            return mink.solve_ik(self.ik, self.tasks, self.period, solver="daqp",
                                 damping=SOLVER_DAMPING, limits=self.limits)
        except Exception as e:  # e.g. the QP has no solution
            if not self._ik_failed:
                log.warning("遥控 IK 求不到解，减速停下：%s", e)
            self._ik_failed = True
            return None


class _VelocityBox(Limit):
    """lo <= joint velocity <= hi, set every cycle (speed limit and acceleration limit)."""

    lo = hi = None

    def compute_qp_inequalities(self, configuration, dt: float) -> Constraint:
        del configuration
        n = len(self.lo)
        return Constraint(G=np.vstack([np.eye(n), -np.eye(n)]), h=np.hstack([self.hi * dt, -self.lo * dt]))


def _look_at(pos, target, roll) -> np.ndarray:
    """Camera rotation: +Z towards the target, +X right (level at roll 0), +Y down."""
    z = target - pos
    z /= np.linalg.norm(z)
    x0 = np.cross(z, UP)
    x0 /= np.linalg.norm(x0)
    x = np.cos(roll) * x0 + np.sin(roll) * np.cross(z, x0)
    return np.column_stack([x, np.cross(z, x), z])


def _roll(rot, pos, target) -> float:
    """Roll of the camera's +X axis from level, around the line to the target."""
    z = target - pos
    z /= np.linalg.norm(z)
    x0 = np.cross(z, UP)
    x0 /= np.linalg.norm(x0)
    x = rot[:, 0]
    return float(np.arctan2(np.dot(np.cross(x0, x), z), np.dot(x0, x)))


def _spherical(pos, target, roll) -> np.ndarray:
    """Radius, azimuth, elevation of pos around target, plus roll."""
    d = pos - target
    r = float(np.linalg.norm(d))
    return np.array([r, np.arctan2(d[1], d[0]), np.arcsin(np.clip(d[2] / r, -1.0, 1.0)), roll])


def _orbit_pos(o, target) -> np.ndarray:
    r, az, el = o[0], o[1], o[2]
    return target + r * np.array([np.cos(el) * np.cos(az), np.cos(el) * np.sin(az), np.sin(el)])
