"""Collision check of a planned trajectory (data doc, section 五 "碰撞检查"; Mac only).

MuJoCo reads the same MJCF as the simulation (RobotConfig.mjcf). Every collision mesh (class
"collision": the convex pieces from the CAD, plus reBot's wrist rest pad) gets a margin of MARGIN,
so one call of MuJoCo's own collision pipeline returns every contact within that distance, with its
signed distance. Those are filtered by the arm's part pairs in shared/validation/collision.py; the
table is the floor plane.
About 0.2 ms per pose. Checked every CHECK_STEP of trajectory time, plus every node.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

import mujoco
import numpy as np

from shared.contracts import RobotConfig
from shared.validation import ROBOT_DIR
from shared.validation.collision import COLLISION_MIN_DISTANCE, RULES, TABLE, TOUCH

FLOOR = "floor"  # the MJCF's ground plane, z = 0: the table top
CHECK_STEP = 0.02  # s of trajectory time between checked samples
MARGIN = 0.012  # m, contacts within this distance are reported (above the largest safety distance)
TOUCH_TOLERANCE = 0.0005  # m, a pair allowed to touch may read this much below 0 (mesh numerics)


@dataclass
class Hit:
    index: int  # trajectory sample
    part: str
    other: str
    distance: float  # m, negative when they overlap
    limit: float  # m
    part_name: str  # what the user sees
    other_name: str

    def clearance_message(self) -> str:
        return (f"{self.part_name}和{self.other_name}相距 "
                f"{self.distance * 1000:.1f} mm，要求至少 {self.limit * 1000:.1f} mm")

    def message(self, dt: float) -> str:
        return f"t={self.index * dt:.2f}s {self.clearance_message()}"


class CollisionChecker:
    def __init__(self, mjcf: str):
        """mjcf: RobotConfig.mjcf, relative to shared/robot/; its part pairs come from RULES."""
        if mjcf not in RULES:
            raise ValueError(f"没有 {mjcf} 的碰撞规则（shared/validation/collision.py）")
        rules = RULES[mjcf]
        self.names = rules.names
        m = mujoco.MjModel.from_xml_path(str(ROBOT_DIR / mjcf))
        for g in range(m.ngeom):
            if m.geom_contype[g] or m.geom_conaffinity[g]:
                m.geom_margin[g] = MARGIN
        self.m, self.d = m, mujoco.MjData(m)
        self.qadr = m.jnt_qposadr.copy()
        self.floor = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_GEOM, FLOOR)
        self.body = [mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_BODY, m.geom_bodyid[g]) for g in range(m.ngeom)]
        # either order of a body pair → the pair as the list writes it, and its limit
        self.canon: dict[tuple[str, str], tuple[str, str]] = {}
        self.limit: dict[tuple[str, str], float] = {}
        for part, others, limit in rules.pairs:
            for other in others:
                pair = (other, TABLE) if part == TABLE else (part, other)
                self.limit[pair] = limit
                self.canon[pair] = self.canon[pair[::-1]] = pair
        self.lock = threading.Lock()  # MjData is not thread-safe

    def distances(self, q) -> dict[tuple[str, str], float]:
        """Closest distance of every checked pair that is within MARGIN at pose q."""
        d = self.d
        d.qpos[:] = 0
        d.qpos[self.qadr] = q
        mujoco.mj_kinematics(self.m, d)
        mujoco.mj_collision(self.m, d)
        out: dict[tuple[str, str], float] = {}
        for c in d.contact[: d.ncon]:
            if c.geom1 == self.floor or c.geom2 == self.floor:
                key = (self.body[c.geom2 if c.geom1 == self.floor else c.geom1], TABLE)
            else:
                key = (self.body[c.geom1], self.body[c.geom2])
            key = self.canon.get(key)
            if key and c.dist < out.get(key, np.inf):
                out[key] = float(c.dist)
        return out

    def check(self, q: np.ndarray, indices) -> Hit | None:
        """First sample (in trajectory order) where a part pair or the table is too close."""
        with self.lock:
            for i in sorted(set(int(x) for x in indices)):
                worst = None
                for key, dist in self.distances(q[i]).items():
                    limit = self.limit[key]
                    allowed = limit - (TOUCH_TOLERANCE if limit == TOUCH else 0.0)
                    if dist < allowed and (worst is None or dist - limit < worst.distance - worst.limit):
                        worst = Hit(i, key[0], key[1], dist, limit, self.names[key[0]], self.names[key[1]])
                if worst:
                    return worst
        return None


_checkers: dict[str, CollisionChecker] = {}
_lock = threading.Lock()


def checker(config: RobotConfig) -> CollisionChecker:
    """One checker per arm model and process (loading the MJCF and its meshes takes a moment)."""
    with _lock:
        if config.mjcf not in _checkers:
            _checkers[config.mjcf] = CollisionChecker(config.mjcf)
        return _checkers[config.mjcf]


def check_indices(n: int, dt: float, node_indices) -> list[int]:
    step = max(1, int(round(CHECK_STEP / dt)))
    return sorted(set(range(0, n, step)) | {n - 1} | set(node_indices))


# ── between the two arms (dual-arm design: placed by Scene, data/computer/scene.json) ──────────────

ARM_GAP = COLLISION_MIN_DISTANCE  # m, the two arms keep at least this apart (user, 2026-12-06: 1 cm)


@dataclass
class PairHit:
    index: int  # trajectory sample (both trajectories run from the same time 0)
    distance: float  # m, negative when they overlap
    part: str  # what the user sees, with the arm's name
    other: str

    def message(self, dt: float) -> str:
        return (f"t={self.index * dt:.2f}s {self.part}和{self.other}相距 {self.distance * 1000:.1f} mm，"
                f"两台臂之间要求至少 {ARM_GAP * 1000:.0f} mm")


class PairChecker:
    """Both arms' MJCFs in one MuJoCo world, each base where the scene places it. Only contacts between a
    part of one arm and a part of the other count (collision filter bits), within ARM_GAP plus a
    little. The P7 model has the camera body (a cylinder on the flange; on the gripper arm it lies inside
    the G2P); the gripper itself is not in the models."""

    def __init__(self, arms: list[tuple[str, str, tuple[tuple[float, float, float], float]]]):
        """arms: (name shown, RobotConfig.mjcf, ((x, y, z), yaw)) of each of the two arms: the base
        frame in the table's world frame (Scene.arms)."""
        world = mujoco.MjSpec()
        self.names: dict[str, str] = {}
        for k, (shown, mjcf, (pos, yaw)) in enumerate(arms):
            frame = world.worldbody.add_frame(pos=list(pos), quat=[np.cos(yaw / 2), 0.0, 0.0, np.sin(yaw / 2)])
            child = mujoco.MjSpec.from_file(str(ROBOT_DIR / mjcf))
            child.option.integrator = world.option.integrator  # no attach conflict warning
            frame.attach_body(child.worldbody.first_body(), f"{k}:", "")
            for body, name in RULES[mjcf].names.items():
                self.names[f"{k}:{body}"] = f"{shown} 臂的{name}"
        m = world.compile()
        prefix = [mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_BODY, m.geom_bodyid[g]).split(":")[0] for g in range(m.ngeom)]
        for g in range(m.ngeom):
            if m.geom_contype[g] or m.geom_conaffinity[g]:  # a collision shape: arm 0 bits 1/2, arm 1 bits 2/1
                k = int(prefix[g])
                m.geom_contype[g], m.geom_conaffinity[g] = (1, 2) if k == 0 else (2, 1)
                m.geom_margin[g] = MARGIN
        self.m, self.d = m, mujoco.MjData(m)
        self.body = [mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_BODY, m.geom_bodyid[g]) for g in range(m.ngeom)]
        self.qadr = [[m.jnt_qposadr[j] for j in range(m.njnt)
                      if mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_JOINT, j).startswith(f"{k}:")] for k in (0, 1)]
        self.lock = threading.Lock()

    def check(self, qa: np.ndarray, qb: np.ndarray, dt: float, *,
              start_a: float = 0, start_b: float = 0, dt_b: float | None = None) -> PairHit | None:
        """First sample closer than ARM_GAP, on the shared timeline. Before and after its run,
        each arm holds the first or last pose respectively."""
        dt_b = dt if dt_b is None else dt_b
        step = max(1, int(round(CHECK_STEP / dt)))
        samples = {0}
        for start, size, native_dt in ((start_a, len(qa), dt), (start_b, len(qb), dt_b)):
            first = int(np.floor(start / dt))
            last = int(np.ceil((start + (size - 1) * native_dt) / dt))
            samples.update(range(first, last, step))
            samples.add(last)
        with self.lock:
            for i in sorted(samples):
                t = i * dt
                ia = min(max(round((t - start_a) / dt), 0), len(qa) - 1)
                ib = min(max(round((t - start_b) / dt_b), 0), len(qb) - 1)
                d = self.d
                d.qpos[self.qadr[0]] = qa[ia]
                d.qpos[self.qadr[1]] = qb[ib]
                mujoco.mj_kinematics(self.m, d)
                mujoco.mj_collision(self.m, d)
                worst = None
                for c in d.contact[: d.ncon]:
                    if c.dist < ARM_GAP and (worst is None or c.dist < worst.dist):
                        worst = c
                if worst is not None:
                    a, b = self.body[worst.geom1], self.body[worst.geom2]
                    if a.startswith("1:"):
                        a, b = b, a
                    return PairHit(i, float(worst.dist), self.names.get(a, a), self.names.get(b, b))
        return None


_pairs: dict[tuple, PairChecker] = {}


def pair_checker(arms: list[tuple[str, str, tuple[tuple[float, float, float], float]]]) -> PairChecker:
    """One checker per placement and process."""
    key = tuple((n, mj, tuple(round(v, 6) for v in pos), round(yaw, 6)) for n, mj, (pos, yaw) in arms)
    with _lock:
        if key not in _pairs:
            if len(_pairs) >= 4:
                _pairs.pop(next(iter(_pairs)))
            _pairs[key] = PairChecker(arms)
        return _pairs[key]
