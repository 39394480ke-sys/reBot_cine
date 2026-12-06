"""在 Blender 后台从场景导出仿真关节角，或重渲染两路视频。用法见 README。"""
import argparse
import csv
import math
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import bpy
from mathutils import Quaternion

PHONE = '01 · Locked phone'
OBSERVER = '02 · Rig overview'
ROOT = Path(__file__).resolve().parent


def export_scene(scene, out):
    labels = [f'{side}_j{i}_rad' for side in ('L', 'R') for i in range(1, 8)]
    links = [scene.objects[f'{side}_link{i}'] for side in ('L', 'R') for i in range(1, 8)]
    zero_inverse = [Quaternion(link['joint_zero_wxyz']).inverted() for link in links]
    rate = scene.render.fps / scene.render.fps_base
    with (out / 'joints.csv').open('w', encoding='utf-8', newline='') as f:
        writer = csv.writer(f, lineterminator='\n')
        writer.writerow(['time_s', *labels])
        for frame in range(scene.frame_start, scene.frame_end + 1):
            scene.frame_set(frame)
            angles = []
            for zero, link in zip(zero_inverse, links):
                relative = zero @ link.matrix_basis.to_quaternion()
                angle = math.remainder(2 * math.atan2(relative.z, relative.w), 2 * math.pi)
                angles.append(f'{angle:.9f}')
            writer.writerow([f'{(frame-scene.frame_start)/rate:.9f}', *angles])
    scene.frame_set(scene.frame_start)
    with (out / 'layout.csv').open('w', encoding='utf-8', newline='') as f:
        writer = csv.writer(f, lineterminator='\n')
        writer.writerow(['object', 'x_m', 'y_m', 'z_m'])
        for name in ('L_base_link', 'R_base_link', PHONE, 'Phone stand · base', 'Product plinth'):
            p = scene.objects[name].matrix_world.translation
            writer.writerow([name, *(f'{v:.6f}' for v in p)])


def film(scene, out):
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        raise SystemExit('请先安装 ffmpeg，并确认在终端输入 ffmpeg 可以运行。')
    rate = f'{scene.render.fps / scene.render.fps_base:.8g}'
    encode = ['-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-crf', '17', '-movflags', '+faststart']
    phone_video = out / '01_手机固定机位.mp4'
    screen = bpy.data.materials['Phone · live camera preview']
    tex = next(node for node in screen.node_tree.nodes if node.type == 'TEX_IMAGE')
    scene.render.image_settings.file_format = 'PNG'
    scene.render.use_overwrite = True
    with TemporaryDirectory(prefix='p7-light-') as tmp:
        for name, subdir in ((PHONE, 'phone'), (OBSERVER, 'observer')):
            scene.camera = scene.objects[name]
            frames = Path(tmp) / subdir
            frames.mkdir()
            scene.render.filepath = str(frames / 'frame-')
            bpy.ops.render.render(animation=True)
            inputs = [ffmpeg, '-v', 'error', '-y', '-framerate', rate, '-start_number',
                      str(scene.frame_start), '-i', str(frames / 'frame-%04d.png')]
            if name == PHONE:
                subprocess.run([*inputs, *encode, str(phone_video)], check=True)
                # 同步更新旁观镜头里那部手机的屏幕。
                tex.image = bpy.data.images.load(str(phone_video), check_existing=False)
                tex.image_user.frame_start = scene.frame_start
                tex.image_user.frame_duration = scene.frame_end - scene.frame_start + 1
                tex.image_user.use_auto_refresh = True
            else:
                layout = ('[0:v]scale=960:540,setsar=1[l];[1:v]scale=960:540,setsar=1[r];'
                          '[l][r]hstack[row];[2:v]format=yuv420p[bar];[bar][row]vstack[v]')
                subprocess.run([*inputs, '-i', str(phone_video), '-i', str(ROOT/'view-labels.png'),
                                '-filter_complex', layout, '-map', '[v]', '-r', rate,
                                '-frames:v', str(scene.frame_end-scene.frame_start+1), *encode,
                                str(out/'02_现场与手机同步对照.mp4')], check=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('export', 'film'))
    parser.add_argument('output', type=Path, nargs='?', default=ROOT/'replay')
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    out = args.output.resolve()
    if out == Path(bpy.data.filepath).parent and args.action == 'film':
        parser.error('请把重渲染输出到独立目录，以保留工程正在读取的手机视频。')
    out.mkdir(exist_ok=True, parents=True)
    if args.action == 'export':
        export_scene(bpy.context.scene, out)
    else:
        film(bpy.context.scene, out)


if __name__ == '__main__':
    main()
