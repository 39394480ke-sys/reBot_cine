"""Force release control via emergency stop toggle.

set_arm_emergency_stop does NOT require a control lease, and the docstring says
"The previous servo session is invalidated for both enable and clear."
This should force the current holder to lose its lease.
"""
import sys
import time
from arm_p7_sdk import AirbotClient

HOST = "192.168.25.201"
PORT = 50071


def log(msg):
    print(msg, flush=True)
    sys.stdout.flush()


log("[1] Creating client (no control lease needed for estop)")
client = AirbotClient(host=HOST, port=PORT, backend="grpc")
log(f"    client = {client}")

try:
    log("[2] Enable emergency stop (force invalidate current lease)...")
    ok = client.set_arm_emergency_stop(True)
    log(f"    set_arm_emergency_stop(True) = {ok}")

    log("[3] Wait 2s...")
    time.sleep(2.0)

    log("[4] Clear emergency stop...")
    ok = client.set_arm_emergency_stop(False)
    log(f"    set_arm_emergency_stop(False) = {ok}")

    log("[5] Wait 3s for service to settle...")
    time.sleep(3.0)

    log("[6] Query service state...")
    state = client.get_service_state()
    if state is not None:
        log(f"    service_state={state.service_state}")
        log(f"    fsm_state={state.fsm_state}")
        log(f"    controller_state={state.controller_state}")
    else:
        log("    state unavailable")

    log("[7] Try acquire_control now...")
    ok = client.acquire_control()
    log(f"    acquire_control() = {ok}")

    if ok:
        log("[8] Got control! Releasing it cleanly so you can run motion examples...")
        client.release_control()
        log("    released")
    else:
        log("[8] Still failed. Another client may still be active.")

finally:
    client.close()
    log("[done]")
