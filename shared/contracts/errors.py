"""Every error code (section 六 of the data doc)."""

from enum import StrEnum


class ErrorCode(StrEnum):
    # Planning issues (PlanResult.issues)
    UNREACHABLE = "UNREACHABLE"
    SINGULAR = "SINGULAR"
    JOINT_JUMP = "JOINT_JUMP"
    JOINT_LIMIT = "JOINT_LIMIT"
    WORKSPACE = "WORKSPACE"
    BAD_CANVAS = "BAD_CANVAS"
    DEGENERATE = "DEGENERATE"
    COLLISION = "COLLISION"  # stage 6: two parts, or a part and the table, closer than allowed

    # Trajectory check (upload failed); JOINT_LIMIT and WORKSPACE above are shared
    VERSION_MISMATCH = "VERSION_MISMATCH"
    DT_MISMATCH = "DT_MISMATCH"
    VEL_LIMIT = "VEL_LIMIT"
    ACC_LIMIT = "ACC_LIMIT"
    JERK_LIMIT = "JERK_LIMIT"

    # Commands
    NOT_OWNER = "NOT_OWNER"
    BAD_STATE = "BAD_STATE"
    UNKNOWN_TRAJ = "UNKNOWN_TRAJ"
    UNKNOWN_CAMERA = "UNKNOWN_CAMERA"
    CAMERA_NOT_CALIBRATED = "CAMERA_NOT_CALIBRATED"
    BAD_START_TIME = "BAD_START_TIME"  # start_at earlier than now or more than 2 s ahead

    # Payload calibration
    CALIB_FAILED = "CALIB_FAILED"

    # Runtime faults
    TRACKING_ERROR = "TRACKING_ERROR"
    MOTOR_FAULT = "MOTOR_FAULT"
    CAN_ERROR = "CAN_ERROR"
    POWER_LOSS = "POWER_LOSS"
    HEARTBEAT_LOST = "HEARTBEAT_LOST"
