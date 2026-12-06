"""Collision checking for planning (stage 6): which parts are checked against which, and how far
apart they must stay (data doc, section 五, "碰撞检查"). The one place for these lists, one per
arm model (RULES, keyed by RobotConfig.mjcf); the planner (shared/planner/collision.py) imports
it. Teleop on the Raspberry Pi does no collision checking.

Parts are MuJoCo bodies. Their collision shapes are the high-fidelity collision meshes of the
MJCF (class "collision", convex pieces from the CAD; reBot's base includes the bottom plate, and
reBot's link5 the wrist rest pad). TABLE is the floor plane of the MJCF, z = TABLE_Z, the table top
the base stands on. The hand-placed boxes (class "collision_box") are not used for planning.
Body pairs the MJCF excludes from contact (<contact><exclude>) are never reported.
"""

from typing import NamedTuple

COLLISION_MIN_DISTANCE = 0.01  # m, the general safety distance
TOUCH = 0.0  # m, parts that already touch at the parking pose: may touch, never press in

BOX_CLASS = "collision_box"  # MJCF class of the collision boxes
EXTRA_GEOMS = ("wrist_rest_pad",)  # other collision shapes that belong to the checked parts
TABLE = "table"
TABLE_Z = 0.0  # m, the table top: the underside of the base plate


class ArmRules(NamedTuple):
    names: dict[str, str]  # body -> what the user sees in messages
    # (part, the parts it is checked against, safety distance)
    pairs: list[tuple[str, tuple[str, ...], float]]


REBOT = ArmRules(
    names={"base_link": "底座", "link1": "旋转底座", "link2": "大臂", "link3": "小臂", "link4": "腕部 link4",
           "link5": "腕部 link5", "link6": "相机支架", TABLE: "桌面"},
    pairs=[
        ("link6", ("base_link", "link1", "link2", "link3", "link4"), COLLISION_MIN_DISTANCE),  # camera bracket
        ("link5", ("base_link", "link1", "link3"), COLLISION_MIN_DISTANCE),  # wrist, with the rest pad
        ("link5", ("link2",), TOUCH),
        ("link4", ("base_link",), COLLISION_MIN_DISTANCE),
        ("link4", ("link1", "link2"), TOUCH),
        ("link3", ("base_link",), COLLISION_MIN_DISTANCE),
        ("link3", ("link1",), TOUCH),
        (TABLE, ("link3", "link4", "link5", "link6"), COLLISION_MIN_DISTANCE),
    ],
)

# P7, measured on 20,000 random poses inside the factory limits pulled in by 0.1 rad (2026-11-25):
# - base_link-link2 stay 4.6-5.5 mm apart in every pose (the shoulder sits in the base): may touch.
# - link5-link7 are 2.7 mm apart at joint6 = 0 and their convex pieces overlap by up to about 1.1 mm
#   near the joint6 limits. Assumed to be the convex pieces being fatter than the parts (not
#   checked against the CAD): excluded in the MJCF, not checked; to confirm on the real arm
#   (shared/robot/p7/README.md).
# - Everything else that can come close (the wrist and flange folding back onto the base or the
#   upper arm, any part from link3 on reaching the table) keeps the general safety distance.
# link7 is the flange the camera mounts on; tool is the vendor's flange marker welded to it.
# camera (2026-12-07): the camera body, a cylinder 50 mm long and 32 mm across out of the flange;
# on the gripper arm it lies inside the G2P. Within the limits it comes no closer than 18 mm to
# link5 and 27 mm to link6, but can fold back onto the base.
P7 = ArmRules(
    names={"base_link": "底座", "link1": "肩部 link1", "link2": "大臂", "link3": "肘部 link3", "link4": "小臂",
           "link5": "腕部 link5", "link6": "腕部 link6", "link7": "末端法兰", "tool": "末端法兰", "camera": "相机", TABLE: "桌面"},
    pairs=[
        ("link7", ("base_link", "link1", "link2", "link3", "link4"), COLLISION_MIN_DISTANCE),
        ("tool", ("base_link", "link1", "link2", "link3", "link4", "link5"), COLLISION_MIN_DISTANCE),
        ("camera", ("base_link", "link1", "link2", "link3", "link4", "link5"), COLLISION_MIN_DISTANCE),
        ("link6", ("base_link", "link1", "link2", "link3"), COLLISION_MIN_DISTANCE),
        ("link5", ("base_link", "link1", "link2"), COLLISION_MIN_DISTANCE),
        ("link4", ("base_link", "link1", "link2"), COLLISION_MIN_DISTANCE),
        ("link3", ("base_link",), COLLISION_MIN_DISTANCE),
        ("link2", ("base_link",), TOUCH),
        # No table check for the P7 (2026-12-06, at the user's request): its shots go close to the
        # table plane. Parts against each other are still checked.
    ],
)

RULES: dict[str, ArmRules] = {  # by RobotConfig.mjcf
    "mjcf/rebotarm_dm_custom_cine.xml": REBOT,
    "p7/mjcf/p7_cine.xml": P7,
}
