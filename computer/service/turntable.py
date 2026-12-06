"""WebSocket-to-SSH transport for the independent board turntable worker.

No serial or pi code is imported here. Motion heartbeats must originate in the browser.
"""
import asyncio
from contextlib import suppress
import json
import os
from pathlib import Path
from urllib.parse import urlparse
from fastapi import WebSocket, WebSocketDisconnect
from shared.contracts.turntable import TurntableCommand, TurntableStatus


class TurntableBridge:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.lock = asyncio.Lock()
        self.ws = None

    async def serve(self, ws: WebSocket):
        # This app is bound to loopback; reject cross-site browser control attempts.
        origin = ws.headers.get('origin')
        if origin and urlparse(origin).netloc != ws.headers.get('host'):
            await ws.close(code=1008)
            return
        await ws.accept()
        if self.lock.locked():
            await ws.send_text(TurntableStatus(connected=False,error='转盘正在另一页面使用').model_dump_json())
            await ws.close()
            return
        async with self.lock:
            self.ws = ws
            proc = None
            tasks = []
            try:
                config_path = self.data_dir/'turntable.json'
                config = json.loads(config_path.read_text()) if config_path.exists() else {}
                args = ['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=4',
                        '-o','ServerAliveInterval=1','-o','ServerAliveCountMax=2',
                        '-o','StrictHostKeyChecking=yes']
                if config.get('ssh_control_path'):
                    args += ['-S', os.path.expanduser(config['ssh_control_path'])]
                args += ['root@192.168.25.202',
                         'cd /root/reBot_cine && exec /root/miniforge3/envs/cine/bin/python -u -m pi.service.turntable']
                proc = await asyncio.create_subprocess_exec(*args,stdin=asyncio.subprocess.PIPE,
                                                            stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
                async def send_commands():
                    while True:
                        command = TurntableCommand.model_validate_json(await ws.receive_text())
                        proc.stdin.write((command.model_dump_json()+'\n').encode())
                        await asyncio.wait_for(proc.stdin.drain(), .3)

                async def receive_status():
                    first = True
                    while True:
                        # the board needs about 5 s to start the worker (slow A55 cores), 5 s between lines after
                        line = await asyncio.wait_for(proc.stdout.readline(), 15 if first else 5)
                        first = False
                        if not line:
                            await asyncio.wait_for(proc.wait(),2)
                            error = (await proc.stderr.read()).decode(errors='replace')[-600:]
                            raise RuntimeError('转盘连接已关闭。'+error)
                        status = TurntableStatus.model_validate_json(line)
                        await asyncio.wait_for(ws.send_text(status.model_dump_json()), .5)
                        if not status.connected:
                            return

                tasks = [asyncio.create_task(send_commands()),asyncio.create_task(receive_status())]
                done, _ = await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            except WebSocketDisconnect:
                pass
            except Exception as exc:
                with suppress(Exception):
                    await asyncio.wait_for(ws.send_text(TurntableStatus(connected=False,error=str(exc)).model_dump_json()),.5)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks,return_exceptions=True)
                if proc:
                    # EOF makes the board stop and restore before exiting.
                    if proc.stdin:
                        proc.stdin.close()
                    try:
                        await asyncio.wait_for(proc.wait(),3)
                    except asyncio.TimeoutError:
                        proc.terminate()
                        with suppress(asyncio.TimeoutError):
                            await asyncio.wait_for(proc.wait(),2)
                        if proc.returncode is None:
                            proc.kill()
                            await proc.wait()
                self.ws = None
                with suppress(Exception):
                    await ws.close()

    async def close(self):
        if self.ws:
            await self.ws.close(code=1001)
