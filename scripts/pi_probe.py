"""Stage-2 acceptance: drive the simulated arm on the Pi from the Mac.

    python scripts/pi_probe.py            teleop (joint, cartesian, target lock), then parking
    python scripts/pi_probe.py --traj     also upload a trajectory, start, pause, resume

Start the service first:  scripts/pi_service.sh start sim
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import time
import urllib.request
import uuid
from pathlib import Path

import numpy as np
import websockets

from shared.contracts import CameraRef, Command, CommandResult, RobotConfig, RobotStatus, TeleopCmd, Trajectory

PI_HOST, PI_PORT = subprocess.check_output(  # pi.env picks the board, so let bash read it
    ["bash", "-c", 'source scripts/pi.env; printf "%s\\n" "$PI_HOST" "$PI_PORT"'],
    cwd=Path(__file__).resolve().parents[1], text=True).split()
HOST = PI_HOST.split("@")[-1]
BASE = f"{HOST}:{PI_PORT}"
CLIENT = str(uuid.uuid4())


class Probe:
    def __init__(self, control, teleop):
        self.control, self.teleop = control, teleop
        self.status: RobotStatus | None = None
        self.log: list[tuple[float, RobotStatus]] = []
        self.waiting: dict[str, asyncio.Future] = {}
        self.seq = 0

    async def reader(self):
        async for text in self.control:
            msg = json.loads(text)
            if "request_id" in msg:
                self.waiting.pop(msg["request_id"]).set_result(CommandResult.model_validate(msg))
            else:
                self.status = RobotStatus.model_validate(msg)
                self.log.append((time.monotonic(), self.status))

    async def cmd(self, type_, payload=None) -> CommandResult:
        rid = str(uuid.uuid4())
        self.waiting[rid] = asyncio.get_running_loop().create_future()
        await self.control.send(Command(request_id=rid, type=type_, payload=payload).model_dump_json())
        r = await self.waiting[rid]
        print(f"  {type_:<16} -> {'ok' if r.ok else 'FAIL ' + str(r.error_code)} {r.message}")
        return r

    async def wait_state(self, *states, timeout=30.0):
        t0 = time.monotonic()
        while self.status is None or self.status.state not in states:
            if time.monotonic() - t0 > timeout:
                raise TimeoutError(f"still {self.status.state if self.status else None}")
            await asyncio.sleep(0.02)

    async def stick(self, seconds, mode, axes, **kw):
        """Hold the deadman and push the stick at 50 Hz, printing the arm every 0.5 s."""
        print(f"\n遥控 {mode} {kw or ''} axes={axes}，{seconds} s")
        t0, shown = time.monotonic(), -1
        while (t := time.monotonic() - t0) < seconds:
            self.seq += 1
            await self.teleop.send(TeleopCmd(seq=self.seq, deadman=True, mode=mode, axes=axes,
                                             speed_scale=1.0, **kw).model_dump_json())
            if int(t * 2) != shown:
                shown = int(t * 2)
                s = self.status
                print(f"  t={t:4.1f}s {s.state.value:<8} q={np.round(s.q, 3).tolist()}  "
                      f"相机 {np.round(s.camera_pose.pos, 3).tolist()}")
            await asyncio.sleep(0.02)
        await self.wait_state("HOLD")  # deadman released: slows down and holds
        print(f"  松开 → {self.status.state.value}  q={np.round(self.status.q, 3).tolist()}  "
              f"相机 {np.round(self.status.camera_pose.pos, 3).tolist()}")


def make_traj(config: RobotConfig, status: RobotStatus, q0, q1, seconds) -> Trajectory:
    dt = 1.0 / config.sample_rate
    x = np.linspace(0, 1, int(seconds / dt) + 1)[:, None]
    s = x**3 * (x * (6 * x - 15) + 10)
    q = np.asarray(q0) + s * (np.asarray(q1) - np.asarray(q0))
    return Trajectory(id=str(uuid.uuid4()), project_id="probe", robot_config_version=config.version,
                      camera=CameraRef(**status.camera.model_dump()), dt=dt, q=q.tolist())


async def main(with_traj: bool):
    config = RobotConfig.model_validate_json(urllib.request.urlopen(f"http://{BASE}/api/robot_config", timeout=3).read())
    def joints(values):
        return [values.get(name, 0.0) for name in config.joint_names]

    async with websockets.connect(f"ws://{BASE}/ws/control?client_id={CLIENT}", max_size=2**24) as control, \
               websockets.connect(f"ws://{BASE}/ws/teleop?client_id={CLIENT}") as teleop:
        p = Probe(control, teleop)
        task = asyncio.create_task(p.reader())
        await p.wait_state(*[s for s in ("DISABLED", "HOLD", "FAULT", "DISCONNECTED")])
        print(f"连上树莓派 {BASE}，仿真={p.status.is_sim}，状态 {p.status.state.value}，配置 v{config.version}")

        await p.cmd("acquire_control")
        if p.status.state == "DISABLED":
            await p.cmd("enable")
        await p.wait_state("HOLD")

        await p.stick(3.0, "joint", joints({"joint2": -0.8, "joint3": -0.8, "joint5": 0.5}))  # lift the arm off the rest pose
        await p.stick(2.0, "cartesian", [0.6, 0, 0, 0, 0, 0], frame="base")  # camera forward (+x)
        await p.stick(2.0, "cartesian", [0, 0, 0, 0, 0.6, 0], frame="camera")  # pan in place
        await p.stick(2.0, "target_lock", [0, 0.5, 0, 0, 0, 0], target_pos=[0.3, 0.0, 0.15])

        if with_traj:
            print("\n轨迹：上传、开始、暂停、继续")
            traj = make_traj(config, p.status, joints({"joint1": 0.4, "joint2": -1.2, "joint3": -1.3, "joint5": 0.6}), joints({"joint1": -0.4, "joint2": -1.0, "joint3": -1.5, "joint5": 0.6}), 4.0)
            await p.cmd("upload", traj.model_dump())
            if (await p.cmd("start")).message:  # far from the start: moves there first
                await p.wait_state("MOVING_TO_START")
                await p.wait_state("HOLD")
                await p.cmd("start")
            await p.wait_state("RUNNING")
            await asyncio.sleep(1.5)
            await p.cmd("pause")
            await asyncio.sleep(1.5)
            t1 = p.status.traj_time
            await asyncio.sleep(0.5)
            print(f"  暂停中 traj_time 停在 {t1:.3f} s，0.5 s 后 {p.status.traj_time:.3f} s")
            await p.cmd("resume")
            await p.wait_state("HOLD")
            print("  轨迹走完，回到 HOLD")


        print("\n失能：先移到停放姿态再失能")
        await p.cmd("disable")
        await p.wait_state("DISABLED", timeout=60)
        print(f"  已失能 q={np.round(p.status.q, 3).tolist()}")
        await p.cmd("release_control")
        task.cancel()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--traj", action="store_true", help="also run a short trajectory with pause and resume")
    asyncio.run(main(ap.parse_args().traj))
