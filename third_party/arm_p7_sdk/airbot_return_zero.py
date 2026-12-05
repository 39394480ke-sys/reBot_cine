"""Return arm to zero with control retry."""
import sys
import time
import traceback
from arm_p7_sdk import AirbotClient, Controller, JointMoveOptions

HOST = "192.168.25.201"
PORT = 50071
TIMEOUT_MS = 15000


def log(msg):
    print(msg, flush=True)
    sys.stdout.flush()


log(f"[1] Creating client to {HOST}:{PORT}")
client = AirbotClient(host=HOST, port=PORT, backend="grpc")
log(f"    client = {client}")

try:
    # Try acquire with retry, waiting for old lease to expire
    ok = False
    for attempt in range(1, 6):
        log(f"[2.{attempt}] acquire_control() attempt...")
        ok = client.acquire_control()
        log(f"    result = {ok}")
        if ok:
            break
        log(f"    wait 5s before retry...")
        time.sleep(5)

    if not ok:
        raise RuntimeError("Failed to acquire control after 5 attempts")

    log("[3] Switch to planning_control...")
    ok = client.switch_controller(Controller.planning_control, timeout_ms=TIMEOUT_MS)
    log(f"    switch_controller(planning) = {ok}")
    if not ok:
        raise RuntimeError("Failed to switch to planning_control")

    log("[4] Query current joint state...")
    state = client.get_arm_joint_state()
    if state is not None:
        log(f"    current angles = {state.angles}")

    log("[5] Move to zero (blocking, slow)...")
    options = JointMoveOptions(
        eff=[8.0] * 7,
        motion_type="ptp",
        sampling_time=0.01,
        allow_planning_time=5.0,
        velocity_scaling_factor=0.1,
        acceleration_scaling_factor=1.0,
        blocking=True,
    )
    result = client.move_joint([0.0] * 7, options, timeout_ms=TIMEOUT_MS)
    log(f"    move_joint result = {result}")

    log("[6] Query joint state after move...")
    state = client.get_arm_joint_state()
    if state is not None:
        log(f"    final angles = {state.angles}")

except Exception as e:
    log(f"[ERROR] {type(e).__name__}: {e}")
    log(traceback.format_exc())
finally:
    log("[7] Switch back to idle...")
    try:
        client.switch_controller(Controller.idle, timeout_ms=TIMEOUT_MS)
    except Exception as e:
        log(f"    switch idle failed: {e}")
    log("[8] Release control...")
    try:
        client.release_control()
    except Exception as e:
        log(f"    release failed: {e}")
    log("[9] Close client...")
    client.close()
    log("[done]")
