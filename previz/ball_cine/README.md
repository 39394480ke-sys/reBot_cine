# 小球广告 · cine 白模

**白模，不是实拍。** 复刻 PR #24（`previz/ball_ad`，小球广告 v5，RullerZhou）的第 3–6 镜：停住 → 夹住、举起来翻面 → 正脸 → 碰一碰。场地换成我们现场的：摆位读 `data/computer/scene.json`（原点在转盘中心，A 道具臂带 G2P，B 摄影臂带相机），两台都用我们自己的 P7 模型和各臂的标定限位。第 1 镜（屏幕）、第 7 镜（字）、第 8 镜（旁观手机）不在这里。

闭环：白模逐帧算关节角 → 导表 → `scripts/import_previz.py` 编排、按我们的限制把两台一起放慢 → 按放慢后的真机时间线再渲染一遍给人看 → 验收后再导进工程库、同步两块板，网页上「两台同时开始」。

## 命令（项目根目录，cine 环境）

```bash
python previz/ball_cine/ball_cine.py check     # 够不够得着、离限位、关节多快、最近距离
python previz/ball_cine/ball_cine.py stills    # 关键帧拼图（后面加秒数就出单帧）
python previz/ball_cine/ball_cine.py film      # 白模时间线视频
python previz/ball_cine/ball_cine.py export    # 关节角.csv + 关节角.meta.json
python scripts/import_previz.py previz/ball_cine/out/关节角.csv --offline --out previz/ball_cine/out/工程.json --traj-out previz/ball_cine/out/轨迹.json
python previz/ball_cine/ball_cine.py real previz/ball_cine/out/轨迹.json   # 真机时间线：再查一遍碰撞，出验收视频
```

输出都在 `out/`（不进仓库）。

## 先这么假设的（都待实测）

- **相机**：机身按法兰上 50 mm 长、直径 32 mm 的圆柱算（2026-12-07 用户给的，加在 P7 模型里，两台臂之间、臂和转盘之间都查它；道具臂那边的圆柱包在 G2P 里面），光心在圆柱前端面中心。水平视场角先照旧按 iPhone 17 Pro Max 1x 的 69° 估。
- **转盘面高 3.65 cm**：按 `scene.json` 的拍摄对象点（球心 7 cm）反推。转盘这一版不转。
- **夹爪**：张开 = 真机全开；夹球 = 闭合比例 0.35（用户实测开度 65%）。模型里夹球按指垫刚贴上球算（约 2.8 档）。
- **白背景板、白纸**只是示意，现场怎么摆再定。
- 表里的 `a_joint…` 是**相机臂**、`b_joint…` 是**夹爪臂**（照 PR #24 的格式，不是臂位 A、B）；`关节角.meta.json` 写明相机臂在 B，`import_previz.py` 按它放。

## 双臂联合的新镜头

[球定景移、慢半拍追球、取放回环：工程和仿真跑法](./duets/README.md) · [看两台臂和成片](./duets/双臂和成片连看.mp4)

## 构图怎么定的

摄影臂离转盘太近（底座前面到转盘中心 38 cm），正前方贴台面或正对着拍都够不着。镜头放在转盘**左前方 60°**（原来 45°，2026-12-07 换成 5 cm 长的相机机身后摄影臂手腕弯不过来，改成 60°）、离球心 21 cm（③）到 20 cm（⑤），朝右后方拍；道具臂从画面右上方探进来。G2P 从上方斜 25° 夹住两侧，举到转盘上方 20 cm，翻 98°，笑脸正对镜头。碰上那一下镜头离球心 8 cm。道具臂一路关节 5 贴着限位（离限位 2°），起步只能从 -Y 方向探进来。

`models/` 里的 G2P 外形和 `g2p_visual.xml`、`g2p_poses.json` 从 PR #24 拷来（求之官方 MIT，许可证见 `models/g2p/LICENSE-auto-atomic-operation.txt`）。
