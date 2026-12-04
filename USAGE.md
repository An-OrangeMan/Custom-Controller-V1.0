# Custom Controller V1.0 使用、部署与维护手册

本文对应仓库的七轴版本：高擎 S2 电机 → RDK X5 经典 CAN → SSH 隧道 → Windows / Linux / macOS 浏览器。电机安装在可拖动的自定义控制器上，用于采集关节姿态。项目不依赖图传、专用上位机软件或 RoboMaster 通信系统。

## 目录

1. [系统组成与设置存放位置](#1-系统组成与设置存放位置)
2. [硬件与软件准备](#2-硬件与软件准备)
3. [从 GitHub 获取项目](#3-从-github-获取项目)
4. [准备 CAN 总线](#4-准备-can-总线)
5. [首次配置电机 ID](#5-首次配置电机-id)
6. [启动采集与反馈](#6-启动采集与反馈)
7. [电脑连接和网页使用](#7-电脑连接和网页使用)
8. [竖直参考零位](#8-竖直参考零位)
9. [关节方向、尺寸与配置](#9-关节方向尺寸与配置)
10. [systemd 服务](#10-systemd-服务)
11. [协议与数据接口](#11-协议与数据接口)
12. [测试与日常检查](#12-测试与日常检查)
13. [故障排查](#13-故障排查)
14. [在 Linux 上提交与更新 GitHub](#14-在-linux-上提交与更新-github)
15. [边界与资料](#15-边界与资料)

## 1. 系统组成与设置存放位置

```text
J1—J2—J3—J4—J5—J6—J7
       共享经典 CAN 总线
                │
         RDK X5：can0
         Python 采集服务
         127.0.0.1:8765
                │ SSH 本地端口转发
         电脑 127.0.0.1:18765
         浏览器：3D / 曲线 / 设零
```

| 位置 | 存放内容 | 断电或关闭后 |
|---|---|---|
| 电机内部 | CAN ID 等电机参数 | 是否持久化取决于参数及是否发送保存指令 |
| RDK `config.json` | 关节与 CAN ID 映射、方向、比例、模型参数 | 文件保留 |
| RDK `config.zero.json` | 通过网页设置的七轴原始位置偏置 | 文件保留，服务重启重新加载 |
| Windows / 其他电脑 | SSH 连接、浏览器显示、导出的 CSV | 关闭隧道后网页断流；RDK 可继续采集 |

修改网页软件零位不会修改电机编码器内部零点；修改电机 ID 后，需要同步软件关节映射。

## 2. 硬件与软件准备

### 2.1 默认电机清单

| 关节 | CAN ID | 电机型号 | 当前正方向 sign |
|---|---:|---|---:|
| J1 | 1 | HTDW-6036-02-DNE | +1 |
| J2 | 2 | HTDW-6036-02-DNE | +1 |
| J3 | 3 | HTDW-5036-02-DNE | +1 |
| J4 | 4 | HTDW-4530-02-DNE | −1 |
| J5 | 5 | HTDW-4530-02-DNE | +1 |
| J6 | 6 | HTDW-3532-02-DNE | +1 |
| J7 | 7 | HTDW-3532-02-DNE | +1 |

完整型号沿用装配清单；经典 CAN 型号查询只能返回部分型号字符。已联调固件版本包括 0.6.5、0.6.6、0.6.8，其他版本需按厂家手册确认。

### 2.2 接线与供电

- 电机使用符合其规格的独立电源。不要从 RDK GPIO 电源脚给电机供电。
- 各电机 CAN_H、CAN_L 按厂家定义接入同一总线，信号参考地、隔离和屏蔽按接口电气规范处理。
- 采用主干总线结构，总线两端各一个合适的终端电阻，避免每台电机都额外并入终端。断电后，正确的两只 120 Ω 终端通常测得约 60 Ω 的 H/L 电阻；板载电路可能影响测量。
- 机械臂需可靠支撑，接线调整在断电状态下完成。
- RDK 需要已配置好的 CAN 控制器和收发器，或兼容 Linux SocketCAN 的 USB-CAN。项目使用操作系统提供的 `can0`，不包含设备树 / 引脚复用 / 驱动安装。

### 2.3 软件环境

- 实机：Linux、Python 3.10+、SocketCAN；已在 RDK X5 系统 3.5.0 环境运行。
- 电脑：支持 SSH 的终端及启用 WebGL 的现代浏览器。Windows 可使用 PowerShell 内置 OpenSSH。
- 后端仅依赖 Python 标准库，不要求安装 pip 包或 ROS。
- Three.js 和 OrbitControls 已保存在 `web/vendor/`，网页无需联网加载 CDN。
- `can-utils` 提供 `candump` / `cansend` 调试工具，采集程序本身不依赖它们。

在 RDK 有网络时可安装：

```bash
sudo apt update
sudo apt install python3 git can-utils
python3 --version
```

## 3. 从 GitHub 获取项目

在 RDK 的用户主目录执行。若 `~/Custom Controller` 已有运行中的项目，不要直接覆盖；先按第 14 节备份和更新。

```bash
cd ~
git clone https://github.com/An-OrangeMan/Custom-Controller-V1.0.git "Custom Controller"
cd ~/"Custom Controller"
```

目录结构：

```text
Custom Controller/
├── README.md                 仓库首页
├── USAGE.md                  本手册
├── config.json               默认七轴运行配置
├── config.zero.json          首次设零后生成，不提交 Git
├── server.py                 CAN、HTTP、SSE 与软件零位接口
├── zero_reference.py         零位文件校验和持久化
├── enable-feedback.py        周期反馈配置工具
├── configs/                  六轴、七轴、双臂模板
├── deploy/                   systemd 用户服务
├── tests/                    自动化测试
└── web/                      网页与本地 Three.js
```

只想体验网页时，可在 Windows 或 Linux 项目目录执行：

```bash
python3 server.py --mode demo
```

Windows 如未配置 `python3`，改用 `python`。打开 <http://127.0.0.1:8765/>。演示数据不来自电机，演示模式不允许保存实机零位。

## 4. 准备 CAN 总线

先检查现状：

```bash
ip -details -statistics link show can0
```

应确认接口存在、处于 UP，bitrate 为 `1000000`，没有持续增长的总线错误或 BUS-OFF。若已经正常，不必重复配置。

下面仅用于已具备驱动与硬件接口、需要设置波特率的场景。它会暂时中断当前 CAN 通信，先停止本项目服务，并确认总线上没有其他依赖该接口的控制程序：

```bash
systemctl --user stop custom-controller.service
sudo ip link set can0 down
sudo ip link set can0 type can bitrate 1000000 berr-reporting on
sudo ip link set can0 up
ip -details -statistics link show can0
```

未安装用户服务时可跳过停止服务一行。若 `can0` 不存在，应先完成适配器 / 驱动配置；更改波特率不能创建缺失的物理 CAN 接口。

## 5. 首次配置电机 ID

### 5.1 原则

首次配置、旧 ID 未知或可能重号时，只接一台目标电机进行配置。多台电机使用同一 ID 时，一条改 ID 指令可能同时修改多台；看到一个回复也不能证明只有一台电机。

Windows 可以通过 SSH 登录 RDK 后执行以下命令，实际 CAN 帧由 RDK 发出。新 ID 必须未占用，支持的 ID 范围按电机手册确认；本项目配置接受 1～126。

### 5.2 示例：旧 ID 1 改成新 ID 8

此处是独立电机配置示例，不是要求修改默认七轴中的 J1。新 ID 8 并不自动加入默认七轴网页。

第一个 SSH 窗口观察：

```bash
candump can0
```

第二个 SSH 窗口查询旧、新 ID：

```bash
cansend can0 00018001#0004
cansend can0 00018008#0004
```

旧 ID 1 应从扩展帧 `00010100` 返回以 `04` 开头的固件信息。新 ID 8 若从 `00010800` 回复，说明已占用。没有回复还需结合接线、供电和通信正常与否判断。

确认后改 ID：

```bash
cansend can0 00018001#03030408
```

应有 `03 00` 参数设置成功应答。再查询新旧编号：

```bash
cansend can0 00018008#0004
cansend can0 00018001#0004
```

确认新 ID 正常回复、旧 ID 不再回复后，向新 ID 保存：

```bash
cansend can0 00018008#030302
```

确认 `00010800` 返回 `03 00`，断电重启后再次查询新 ID，验证持久化。不要在没有验证新 ID 的情况下继续批量配置。

命令中的 ID 使用十六进制：十进制 10 为 `0A`。改 ID 命令格式为 `03 03 04 新ID`，发送帧扩展 ID 为 `0x18000 | 旧ID`；保存命令是 `03 03 02`，发给新 ID。

已装配机械臂更改 ID 后，应停止采集、修改 `config.json` 中对应关节的 `motor_id`，并处理旧零位映射（见第 9 节），再重新启动。

## 6. 启动采集与反馈

### 6.1 开启每轴 100 Hz 周期反馈

在 RDK 项目目录执行：

```bash
python3 enable-feedback.py --ids 1 2 3 4 5 6 7 --hz 100
```

脚本仅发送周期反馈配置，不发送 STOP、位置、速度、力矩、改 ID、编码器清零或保存参数命令。输出“requested”仅表示已向接口发送，必须在网页或 `/api/state` 中验证实际接收频率。

反馈配置是否断电保留取决于电机设置；重新上电后没有反馈，可再次执行。不要仅为方便上电而随意保存整套电机参数。

### 6.2 前台启动

```bash
python3 server.py --mode socketcan --interface can0
```

该服务只监听 RDK 的 `127.0.0.1:8765`。保持终端运行；按 Ctrl+C 停止。若已经有 systemd 服务使用此端口，不要同时启动第二个实例。

### 6.3 参数

| 参数 | 用途 |
|---|---|
| `--mode demo` | 无硬件模拟数据 |
| `--mode socketcan` | Linux 实机 CAN 接收 |
| `--interface can0` | CAN 接口名，默认 can0 |
| `--port 8765` | HTTP 服务端口 |
| `--config 文件路径` | 选择关节配置 |
| `--init-feedback` | 高级选项：发送 STOP 和 200 Hz 周期配置 |

日常启动推荐“默认采集服务 + `enable-feedback.py`”。`--init-feedback` 会改变电机工作模式，可能取消原有支撑力；它不是默认开启项，也不是设零命令。

## 7. 电脑连接和网页使用

在 Windows PowerShell 或其他电脑终端执行，替换用户名和 IP：

```powershell
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -L 127.0.0.1:18765:127.0.0.1:8765 RDK_USER@RDK_IP
```

保持窗口打开，访问 <http://127.0.0.1:18765/>。首次 SSH 连接应核对设备身份指纹。以后可以在电脑 SSH 配置中设置自己的主机别名。

| 网页区域 | 含义 |
|---|---|
| 数据来源 | 实机必须是 RDK X5 / SocketCAN，DEMO 是模拟 |
| 在线关节 | 默认应为 7/7，在线不等于无故障，结合有效状态看 |
| 最慢轴接收频率 | 各轴最近 1 秒接收计数的最小值 |
| 最大反馈年龄 | X5 收到最新样本距当前的时间，不是网络往返延迟 |
| 关节卡片 | 角度、角速度、CAN ID、在线 / 超时 / 故障状态 |
| 三维模型 | 鼠标拖动旋转、滚轮缩放、右键平移；可切换观察视角 |
| 轨迹与轴向 | 显示或隐藏末端轨迹、各关节旋转轴 |
| 曲线 | 最近 12 秒的关节角度 |
| 导出 CSV | 导出浏览器当前缓存的数据，最多约 120 秒 |

CAN 每轴约 100 Hz；后端 SSE 约 30 Hz，CSV 是浏览器快照，不是完整 100 Hz 原始 CAN 录波。实机模式禁用自动演示、手动滑条和演示模型回零。

关节反馈超过配置的 100 ms 或有故障时，所属机械臂姿态冻结；网络数据超过约 500 ms 未更新时显示连接中断。最后一个姿态只表示历史值。

## 8. 竖直参考零位

1. 将实物摆成竖直向上的参考姿态并保持静止。沿竖直轴旋转的关节也要摆到期望的零角方向，单看连杆竖直不能确定它的转角。
2. 等待 7/7 在线，按钮旁显示反馈有效且已静止。
3. 点击 **设置当前位置为零点**。
4. 确认实物已摆正后点击 **已竖直放好，保存零位**。
5. 页面显示已保存及版本号；当前七个角度接近 0°，模型沿世界 +Y 竖直向上。

后端采用自己接收的最新原始位置，不信任浏览器上传角度。每轴必须无故障、反馈新鲜，连续静止至少 0.5 秒；检查窗口最多约 0.75 秒，速度不超过 1°/s、位置波动不超过 0.25°。运动、缺失反馈或故障时禁用 / 拒绝操作。

零位默认保存到 `config.zero.json`。文件按原子替换写入，保存失败不改变当前偏置；重启或刷新后继续加载。再次设置会覆盖软件参考零位。所有网页通过零位版本号更新，并清除旧坐标系下的曲线和轨迹。

使用 `--config configs/single-seven.json` 时，零位路径是 `configs/single-seven.zero.json`，与默认 `config.zero.json` 是两个独立文件。不要误以为切换配置自动继承旧零位。

软件零位不会使机械臂自动运动，也不改写电机内部编码器零点。若电机掉电后原始坐标发生变化，需重新核对并设零。轴向、比例与真实几何仍需独立标定。

## 9. 关节方向、尺寸与配置

### 9.1 角度公式

```text
显示角度（度） = sign × 360 × (position_turn − zero_turn) / ratio
显示角速度（度/秒） = sign × 360 × velocity_turn_s / ratio
```

`ratio` 取决于反馈轴与目标关节轴的实际关系，不能凭电机型号盲目填写减速比。当前配置为 1。

### 9.2 字段说明

| 字段 | 含义 |
|---|---|
| `motor_id` | 对应 CAN 电机编号，必须唯一 |
| `sign` | +1 或 −1，改变角度和角速度正方向 |
| `zero_turn` | 配置的原始圈数偏置；有效零位文件加载后覆盖 |
| `ratio` | 原始反馈与目标关节转角的比例 |
| `axis` | 关节局部单位旋转轴，同步用于模型电机外形 |
| `origin_m` | 当前关节坐标原点相对上一连杆末端的平移，米 |
| `origin_rpy_deg` | 固定坐标旋转，度，Rz(yaw) Ry(pitch) Rx(roll) |
| `link_m` | 当前关节到下个关节的连杆向量，米 |
| `radius_m` | 模型电机外壳半径，米 |
| `stale_ms` | 判断反馈超时的阈值 |

默认七轴转轴依次为 Y、Z、Y、Z、Y、Z、Z；零位姿态下 Y 为竖直、Z 为水平。J4 sign=−1，其余为 +1。连杆 Y 长度依次为 0.12、0.26、0.22、0.10、0.14、0.08、0.06 m，仅作示意。

### 9.3 校准建议

先摆正并设置零位，再逐个缓慢转动关节，确认 CAN ID、三维关节对应关系及角度正方向。安装方向错时调整 `axis`；旋转方向反时调整 `sign`；尺寸不一致时测量并调整 `origin_m` / `link_m`。不要把这三种问题混在一起。

修改配置前停止服务并备份。零位签名绑定关节名称、ID、型号、sign 和 ratio；这些值变化时，旧零位将拒绝加载。最简单的处理是备份并移走旧文件，重新摆直设零：

```bash
systemctl --user stop custom-controller.service
mkdir -p backups
cp config.json backups/config-before-change.json
if [ -f config.zero.json ]; then
  mv config.zero.json "backups/config-$(date +%Y%m%d-%H%M%S).zero.json"
fi
# 此时编辑 config.json，保存后再启动
systemctl --user start custom-controller.service
```

仅改变轴向 / 几何不会更改上述签名；仍应核对零位实物含义。不要手工伪造签名来绕过映射校验。此前本装置的 J4 修正经过受控迁移保留原始偏置，不代表一般编辑都能自动迁移。

### 9.4 六轴与双臂模板

```bash
python3 server.py --mode demo --config configs/single-six.json
python3 server.py --mode demo --config configs/dual-arm.json
```

双臂模板为左 1～7、右 8～14，两个机械臂独立判断有效性。周期反馈脚本目前读取根目录 `config.json` 做屏蔽检查；使用自定义配置时先核对目标 ID。网页软件零位保存当前支持单臂六轴 / 七轴，双臂模式禁用该功能。

## 10. systemd 服务

安装脚本要求项目目录为 `~/Custom Controller`。若已有不同内容的服务文件，它会拒绝覆盖，需要先人工比较。

```bash
cd ~/"Custom Controller"
sh deploy/install-service.sh
```

常用操作：

```bash
systemctl --user status custom-controller.service
systemctl --user restart custom-controller.service
systemctl --user stop custom-controller.service
journalctl --user -u custom-controller.service -n 80 --no-pager
```

这是用户服务，默认与用户的 systemd 会话相关。需要退出 SSH 后及开机无人登录也运行时，可显式启用 linger：

```bash
sudo loginctl enable-linger "$USER"
loginctl show-user "$USER" -p Linger
```

开机自启还要求物理 `can0` 已由系统配置并启用。服务不会创建 CAN 接口，也不会默认自动开启电机周期反馈。电机未反馈时，网页仍会显示等待 / 离线。

## 11. 协议与数据接口

### 11.1 本项目使用的经典 CAN 格式

- 主机发送扩展 ID：`0x18000 | motor_id`。
- 电机回复扩展 ID：`0x10000 | (motor_id << 8)`。
- 状态帧 DLC=8：`0E error position_i16 velocity_i16 torque_i16`，三项 int16 为小端有符号数。
- 原始位置：`position_i16 / 10000` 圈。
- 原始速度：`velocity_i16 / 4000` 圈/秒。
- 力矩反馈：`torque_i16 / 100` N·m。
- 100 Hz 周期配置载荷：`03 00 05 0E 10 27 00 00`，周期 10000 微秒。

后端过滤标准帧、RTR、错误帧、长度错误和非白名单电机；错误帧单独计数。错误码具体含义按电机手册确认。

### 11.2 HTTP / SSE

| 路径 | 方法 | 作用 |
|---|---|---|
| `/api/config` | GET | 当前模型配置和会话操作令牌 |
| `/api/state` | GET | 一次状态快照，schema=2 |
| `/api/events` | GET | SSE 连续快照，约 30 Hz |
| `/api/zero` | POST | 保存软件零位，不发送 CAN 清零指令 |

零位请求需要同源 Origin、会话令牌、当前 session / revision 及明确竖直确认。正常使用网页按钮即可，不要把令牌写进公开文档或截图。服务仅绑定回环地址，通过 SSH 使用；没有开放电机运动控制 API。

## 12. 测试与日常检查

在项目根目录执行：

```bash
python3 -m unittest discover -s tests -v
```

当前 24 项测试覆盖协议解码、符号与缩放、超时、HTTP/SSE、零位持久化及异常拒绝。单元测试不会向实物总线发送 CAN 指令。

Linux 可另建虚拟 CAN 做接收链路测试，名称必须是真正的 `vcan`，不要使用物理 `can0`：

```bash
sudo modprobe vcan
sudo ip link add dev vcan_cc type vcan
sudo ip link set vcan_cc up
python3 tests/socketcan_smoke.py vcan_cc
sudo ip link delete vcan_cc
```

此脚本使用端口 18766；若被占用先停止对应测试实例。默认七轴应接收 560 个初始状态帧，并验证单轴 / 全部超时。若命令中途失败，仍要删除本次创建的虚拟接口。

日常核对：7/7 在线、错误码 0、接收频率约 100 Hz、反馈年龄通常十几毫秒内、缓慢移动时对应关节变化。CPU / 网络拥塞会影响时延，应以现场测量为准。

## 13. 故障排查

| 现象 | 优先检查 |
|---|---|
| SSH 连不上 | RDK 供电、IP、电脑与板卡网络、SSH 服务和用户名 |
| 浏览器无法打开 18765 | 隧道窗口是否还在、转发是否成功、RDK 服务是否在监听 8765 |
| 端口已占用 | `ss -ltnp`（Linux）或 `Get-NetTCPConnection -LocalPort 18765`（Windows），不要重复启动 |
| 显示 DEMO | 打开的是模拟服务；实机入口应通过 SSH 指向 RDK 的 socketcan 服务 |
| 七轴全部离线 | 电机独立电源、can0 UP、1 Mbps、接线、周期反馈是否开启 |
| 只有部分关节在线 | CAN ID 映射、重号、某段接线或个别电机供电 |
| CAN 错误持续增长 / BUS-OFF | 终端、电气连接、波特率、重号、电源；先修复原因再恢复接口 |
| 设零按钮不可点 | 查看按钮旁提示：反馈缺失、故障、运动、等待连续静止或演示模式 |
| 设零提示版本 / 来源无效 | 服务刚重启或另一窗口更新了零位；刷新页面重试 |
| 启动提示 saved zero 不匹配 | 配置映射 / sign / ratio 变更；备份旧零位后重新标定 |
| 无法保存零位 | 配置目录写权限、磁盘空间、文件系统状态 |
| 3D 黑屏但角度正常 | WebGL、浏览器硬件加速、本地 vendor 文件是否完整 |
| 模型方向与实物相反 | 区分 sign、axis、机械零位及比例，逐轴核对 |
| HTTPS / GitHub 证书时间错误 | `date -u` 检查板卡时钟，联网后配置可靠时间同步；不要关闭证书验证 |

重启采集服务不会自动修复接线或电机 ID 冲突。诊断过程中记录 `ip -details -statistics link show can0` 的错误计数增量，历史累计错误不等于当前还在出错。

## 14. 在 Linux 上提交与更新 GitHub

### 14.1 首次发布

本项目首次提交和推送在 RDK Linux 上完成。仓库地址：<https://github.com/An-OrangeMan/Custom-Controller-V1.0>。GitHub 仓库名使用连字符替代标题中的空格。

推送要求 RDK 能访问 GitHub、系统时钟正确且具有写入认证。此次发布使用电脑提供的临时 SSH 网络转发和一次性凭据传递，未在 RDK 保存 GitHub 令牌或永久代理。后续自行推送前，需要为 RDK 配置可用网络和自己的 GitHub 认证；仅能 SSH 连接电脑不代表板卡已经可以访问互联网。

其他用户应在自己账号下创建仓库或 Fork，并将 remote 指向自己有写权限的地址。GitHub HTTPS 推送需要 CLI 登录 / 凭据管理器 / 令牌，不能使用 GitHub 网页密码。令牌不要写入 remote URL、脚本或仓库。

```bash
cd ~/"Custom Controller"
git status
git remote -v
git diff
git add README.md USAGE.md .gitignore config.json configs server.py zero_reference.py enable-feedback.py web tests deploy THIRD_PARTY_NOTICES.md start-demo.cmd
git diff --cached --stat
git commit -m "Update controller configuration and documentation"
git push origin main
```

初次使用 Git 的设备还需要设置提交身份，可使用 GitHub 提供的 noreply 邮箱：

```bash
git config user.name "YOUR_NAME"
git config user.email "YOUR_GITHUB_NOREPLY_EMAIL"
```

### 14.2 `.gitignore` 的作用

已排除：个人零位 `*.zero.json` 及临时文件、凭据、环境文件、Python 缓存、日志、CSV 录波、压缩包、备份、个人部署与联调历史、供应商 PDF。源码 `web/vendor/` 和第三方许可证保留。

`.gitignore` 不会自动移除已经被 Git 跟踪的文件。每次提交前检查：

```bash
git status --short
git diff --cached --name-only
git check-ignore -v config.zero.json
```

不要使用 `git add -f` 强行加入被排除的个人标定或凭据。原始协议 PDF 与历史记录仍可保留在设备目录，不必删除。

### 14.3 更新运行中的项目

更新前停止服务、备份实际配置和零位；仅在工作区已提交或妥善保存本地修改时拉取，避免覆盖现场参数：

```bash
systemctl --user stop custom-controller.service
mkdir -p backups
cp config.json "backups/config-$(date +%Y%m%d-%H%M%S).json"
if [ -f config.zero.json ]; then
  cp config.zero.json "backups/config-$(date +%Y%m%d-%H%M%S).zero.json"
fi
git status
git pull --ff-only
python3 -m unittest discover -s tests -v
systemctl --user start custom-controller.service
```

若拉取、测试或零位匹配失败，先处理错误再启动。代码更新保留被忽略的零位文件，但配置变化可能使它不再适用。浏览器刷新以加载最新模型和操作令牌。

## 15. 边界与资料

- 默认模型尺寸和姿态映射是本套装置的联调示意，不是精确 CAD 或已完成标定的数字孪生。
- 没有实现重力补偿、双向力反馈、机械限位保护或机器人运动控制。
- 连续接收和网页显示正常不能证明长期无丢帧，也不替代逐轴机械标定。
- RDK 接口引脚、电气规格和系统安装按对应板卡版本的官方资料操作。
- 本手册基于项目实现和现场联调；引用官方资料入口不代表所有步骤均由官方验证。

官方资料：<https://developer.d-robotics.cc/rdk_x_doc/RDK?v=3.5.0&p=RDK+X5>。第三方组件说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
