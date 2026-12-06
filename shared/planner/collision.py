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
from shared.validation.collision import RULES, TABLE, TOUCH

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
