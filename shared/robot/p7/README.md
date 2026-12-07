# P7 cine 模型

P7 的模型资产和出厂配置 `defaults/robot_config.json`（calibrated 为 false；`python -m pi.service --arm p7` 从它开始）。仿真、遥控逆解和编排碰撞检查用 `mjcf/p7_cine.xml`，三维视图用 `urdf/p7_cine.urdf`。

**MJCF 里手工加的（重新生成模型时要保留）**：
- `<contact><exclude>`：相邻 link 的 7 对（base_link–link1 到 link6–link7），以及 link5–link7。base_link–link1 不排除时，底座和 link1 的凸块在示例姿态 (0,-0.65,0,-1.2,0,0.2,0) 互相穿入约 11 mm，仿真里第一个关节被顶偏约 0.07 rad。link5–link7 在 joint6 = 0 时相距 2.7 mm，靠近 joint6 限位时凸块重叠，最多约 1.1 mm（2026-11-25 在收紧 0.1 rad 的限位内量的，joint6 = 0.668 rad 时 1.06 mm）。我们推测重叠来自凸块比实物胖（凸块分解本来就会把零件算胖一点），真机在 joint6 限位内这两节碰不上，但这只是推测，没有原始 CAD 核对过。目前这一对既不算物理接触，也不做编排碰撞检查。**待真机核对**：joint6 到两头限位时，腕部和法兰之间是否还有缝。
- `<custom><numeric name="brakes" data="1"/>`：P7 空闲时抱闸；仿真失能后原地锁住，不像 reBot 那样掉下来。

- `urdf/p7_cine.urdf`：求之 AIRBOT P7 厂家 v4.5 SolidWorks URDF，保留所有关节变换、轴、弧度限位、质量、质心、惯量和原 `tool`。导出日志日期 2026-08-27，导出器 1.6.0-4-g7f85cfe / 1.6.7995.38578。厂家文件未附开放源代码许可证，不能将其几何宣称为 MIT。
- `meshes/visual/`：厂家 9 个 STL 用 fast-simplification 0.2.0 二次误差简化：底座 16,000 面、link4 15,999 面，其余活动 link 各 11,000 面；tool 保留原始 152 面，单位米，没有缩放、平移或更换几何来源。
- `meshes/collision/`：从厂家网格的独立 9,000 面中间版本用 CoACD 1.0.14 分解，各输出再取凸包。参数 threshold=0.05、max_convex_hull=32、preprocess_resolution=60、resolution=2000、mcts_nodes=20、mcts_iterations=100、mcts_max_depth=3、seed=7。细孔和内部结构被近似，不能视为制造精度的外形。
- `mjcf/p7_cine.xml`：按同一 URDF 的树、变换和显式惯量生成；floor 在 z=0。visual/group 2 不参与物理，collision/group 3 参与物理并供后续编排使用；collision_box/group 4 不参与物理，是每个 link 的全部碰撞网格自动生成的有向包围盒，今后须人工调整。编排部件对清单见 `shared/validation/collision.py` 的 `P7`。
- `LICENSE-OpenGHz.txt`：参考仓库 [OpenGHz/auto-atomic-operation](https://github.com/OpenGHz/auto-atomic-operation) 的 MIT 许可证（Copyright 2026 Ge Haizhou）。仅参考 `p7_arm_v4_with_umi_gripper_v3.xml` 的仿真参数，没有采用旧版 `p7_arm_with_g2p.xml`、夹爪、几何、惯量或 gravcomp。

## 相对原件的改动

第 4 关节从 `link4` 改名 `joint4`，七关节依次为 joint1…joint7。网格改成相对 URDF 的 `../meshes/…` 路径，与 reBot 相同。J1–J4 velocity=π rad/s，J5–J7 velocity=2π rad/s，来自用户提供的官方最大速度。全部 effort=1 N·m，是刻意偏低的非零占位值，没有可靠额定力矩来源，不代表可用负载能力，不能用于真机控制。保留厂家弧度限位；它们实际上比用户给出的整数度范围约向内收 1°，没有擅自放宽。

OpenGHz 的七个 position 执行器都是 kp=400、kv=40；关节 damping=3、armature=0.03、frictionloss=0.05，全部照录。执行器和关节同名，ctrlrange 改用厂家限位；kv 编译进 actuator_biasprm[:,2]=-40。参考 XML **没有 forcerange**，本模型也不虚构额定力矩上限，仿真执行器默认不限力；URDF effort 占位不等于仿真力限制。所有这些参数都不是实测电机参数。

## 相机机身（2026-12-07 加）

tool0 下挂无质量的 `camera`：沿 tool0 +Z 从法兰面伸出 50 mm、直径 32 mm 的圆柱（URDF 一个 link，MJCF 一个 body，visual 和 collision 各一个 cylinder），代表摄影臂的相机，编排碰撞检查（`shared/validation/collision.py` 的 `camera` 对底座到 link5）和两台臂之间的检查都算它。道具臂也是同一个模型：G2P 根部离法兰 80 mm 内截面都超过 Ø44 mm，圆柱整个包在夹爪里，相当于夹爪体积的保守下限（夹爪本身仍不在模型里）。MJCF 排除 camera–link7、camera–tool（贴着法兰）。限位内随机 20,000 组姿态：离 link5 最近 18 mm、link6 27 mm，能折回碰到底座。不改质量、惯量和重力补偿。

## tool0 和桌面

link7 的局部 x=-0.062 m 平面有 186 个朝 -X 的三角面，面积 0.00163850956 m²，圆形外缘半径约 0.0279 m；带孔端面的面积重心不是圆心。结合圆形外缘和厂家 tool_fixed 的平移，法兰中心取 `(-0.062, 0, 0)`。全网格最小 x=-0.06210000068 m 是局部凸出部分，不能拿它代替主安装面。

保留厂家的 tool_fixed；另从 link7 固定连接无质量 tool0，位置与 tool 相同。tool0 三个轴在 link7 中分别为 `(0,-1,0)`、`(0,0,1)`、`(-1,0,0)`。这使零位方向与 reBot 基准一致：+X 近似朝基座 +Z，+Y 朝基座 -Y，+Z 朝基座 +X。相机坐标另由未来挂载变换定义。原 URDF 的截断 RPY 保留，不将近似 π/2 擅自改成精确值。

base_link 原始网格最低 z=-9.33361860e-11 m（浮点误差），底面就是 z=0，MJCF 底座无需抬高。零位是肘部抬起、腕部折回的姿态，法兰朝基座 +X，原 tool 方向近似与基座同向。

## 待真机确认

SDK 零位、转轴正向与 URDF 是否一致；本体各质量、质心与惯量；法兰中心及安装面、相机支架偏移；各关节真实力矩和仿真执行器参数；凸包的腕部间隙与人工碰撞排除规则。未装夹爪或相机，也不表示全部关节限位内的姿态都无碰撞。

处理脚本、原件、环境日志、数值验收 JSON 和渲染图放在忽略的 `p7_src/`，不属于模型运行依赖。CoACD 因每 link 32 块限制曾报告凹度超过 0.05（例如底座 0.2247），因此该阈值不是最终保证的几何误差。所有非相邻对的距离核对见下。


底座碰撞凸包预处理曾外扩到 z=-0.00104311543 m；已按厂家平底 z=0 裁切这些凸包，并重新取凸包，没有整体抬高机械臂。tool 的零惯量在 MJCF 用 `diaginertia="0 0 0"` 表示（固定 body），以免 fullinertia 特征值分解拒绝零矩阵；质量仍为 1e-7 kg，未合并、删掉或人为增大惯量。

## 数值验收（2026-11-20）

临时 Python 3.12 环境：MuJoCo 3.16.0、Pinocchio 4.1.0。各 link 的 URDF inertial 数值属性与厂家原件逐项相同；MJCF 重建的惯量张量最大误差 4.34e-18 kg·m²，各 body 质量误差为 0。

| 项目 | 结果 |
| --- | --- |
| Pinocchio | nq=nv=7；joint1…joint7；visual 9 个，collision 257 个网格成功加载 |
| MuJoCo | nq=nv=nu=7；关节与执行器 joint1…joint7 顺序一致；9 个自动 OBB |
| 总质量（含底座和 tool） | 厂家/整理 URDF/MJCF 均为 5.2560717 kg；固定基座 Pinocchio 的动态质量求和不含底座，不能用它代替整机质量 |
| q=0，tool / tool0 位置（m） | (0.200255674048, -0.000003138795, 0.323452751156) |
| q=0，tool0 四元数 (w,x,y,z) | (-0.000001298679, 0.707107719375, -0.000001298673, 0.707105842994) |
| q=0，重力力矩（N·m） | (0, -1.798582641960, 0.029177447731, -3.143278156301, -0.001137665737, -0.000000002753, 0.030660696044) |
| 全限位均匀随机 20 组，seed=7 | tool0 位置差 ≤5.69e-16 m；朝向差 ≤9.85e-16 rad；零速 qfrc_bias/computeGeneralizedGravity 差 ≤6.22e-15 N·m |
| 可视网格大小 | 4,908,306 bytes（4.908 MB） |
| 简化采样误差 | 每个活动 link/底座双向各 3,000 个表面点，最大 0.001869 m、各 link 的 99 分位最大 0.000876 m；是采样结果，不是严格 Hausdorff 上界；主要损失为内部小孔/细节 |

各 body 质量 kg：base_link 1.0686712；link1 0.8802401；link2 0.8536904；link3 0.3218075；link4 1.1242799；link5 0.5599825；link6 0.3558051；link7 0.0915949；tool 0.0000001；tool0 0。

距离使用 `mj_geomDistance` 直接遍历全部不同非相邻 link 的凸块对，不依赖物理接触过滤，也没有屏蔽 link5–link7。以下姿态角单位 rad，未检查姿态之间的运动轨迹。

| 姿态 q | 非相邻最小距离 m | 最近 link 对 |
| --- | --- | --- |
| (0,0,0,0,0,0,0) | 0.002719327141 | link5–link7 |
| (0,-0.65,0,-1.2,0,0.2,0) | 0.002745088657 | link5–link7 |
| (0.3,-0.3,0.2,-0.6,0.2,0.1,-0.2) | 0.002883497641 | link5–link7 |
| (-0.4,-0.5,-0.3,-0.9,-0.2,-0.2,0.3) | 0.001827448916 | link5–link7 |

四组的全体网格–floor 最小距离均为 -1.331e-10 m，是底座–floor 的浮点接触；裁切底座的 `col_base_link_008` 正好贴桌面。无小于 -1e-7 m 的穿透。q=0 排除固定底座后离地最小 0.092802209879 m。非相邻 link 没有贴合对；相邻关节处及 tool 标记与法兰属于结构连接，按验收约定不作自碰撞对。（这是 2026-11-20 的核对；之后 MJCF 加了上面说的接触排除，含 link5–link7。）

640×480 离屏渲染：`p7_src/render_zero.png` 和 `p7_src/render_extended.png`，仅 visual 和桌面可见。已检查零位与伸展姿态外观；未实际运行浏览器 urdf-loader（使用与现有模型相同的相对 STL 路径，Pinocchio 几何加载已通过）。

主要命令（在项目根目录）：

```sh
MAMBA_ROOT_PREFIX="$PWD/p7_src/.mamba" CONDA_PKGS_DIRS="$PWD/p7_src/.mamba/pkgs" mamba create --no-rc -p "$PWD/p7_src/p7-mesh" -c conda-forge python=3.12 mujoco pinocchio trimesh pip -y
PIP_CACHE_DIR="$PWD/p7_src/.pip-cache" p7_src/p7-mesh/bin/python -m pip install coacd fast-simplification pillow rtree shapely
PYTHONPATH="$PWD" p7_src/p7-mesh/bin/python p7_src/process_mesh.py
PYTHONPATH="$PWD" p7_src/p7-mesh/bin/python p7_src/refine_visual.py
PYTHONPATH="$PWD" p7_src/p7-mesh/bin/python p7_src/clip_base.py
PYTHONPATH="$PWD" p7_src/p7-mesh/bin/python p7_src/build_model.py
PYTHONPATH="$PWD" p7_src/p7-mesh/bin/python p7_src/verify_model.py
PYTHONPATH="$PWD" p7_src/p7-mesh/bin/python p7_src/inspect_visual.py
PYTHONPATH="$PWD" p7_src/p7-mesh/bin/python p7_src/extra_checks.py
```

以上是一次性资产处理与验收，不是测试套件，也不导入 computer/ 或 pi/。

临时环境已用 `mamba remove --no-rc --offline -p "$PWD/p7_src/p7-mesh" --all -y` 卸载，再删除项目内该目录剩余 pip 包和本次专用缓存；未修改 cine 环境或项目依赖。
