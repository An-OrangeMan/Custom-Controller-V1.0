# Custom Controller V1.0

基于高擎 S2 电机与 RDK X5 的七轴自定义控制器姿态采集项目：经典 CAN 采集、SSH 通信、浏览器三维显示，以及竖直参考姿态的软件零位保存。

**详细文档：[使用、部署与维护手册](USAGE.md)**

```text
7 台 S2 电机 → 经典 CAN 1 Mbps → RDK X5 / SocketCAN
                                      ↓ HTTP + SSE
                          SSH 隧道 → 电脑浏览器 / Three.js
```

本项目用于电机安装在自定义控制器上的角度采集，与 RoboMaster 通信链路无关。当前不提供电机位置、速度、力矩控制或力反馈。

## 功能

- 默认单臂七轴，CAN ID 1～7；保留六轴及双臂十四轴配置模板。
- 七轴角度、角速度、在线状态、故障码、接收频率和反馈年龄。
- 三维观察、末端轨迹、角度曲线与 CSV 导出。
- 网页保存竖直软件零位；反馈缺失、故障或运动时拒绝设置。
- 超时冻结姿态并提示，不用模拟数据补齐实机反馈。
- Python 3.10+ 标准库后端；Three.js 本地提供，运行时无需 CDN。

## 无硬件演示

```bash
python3 server.py --mode demo
```

Windows 使用 `python server.py --mode demo`。打开 <http://127.0.0.1:8765/>，页面明确显示模拟数据。

## 实机快速启动

前提：Linux 已存在可用的 `can0`，经典 CAN 1 Mbps，七台电机 ID 唯一且已正确接线供电。首次使用先阅读 [详细手册](USAGE.md)。

```bash
cd ~/"Custom Controller"
python3 enable-feedback.py --ids 1 2 3 4 5 6 7 --hz 100
python3 server.py --mode socketcan --interface can0
```

在电脑另开终端，将 `RDK_USER@RDK_IP` 换成实际 SSH 地址：

```bash
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -L 127.0.0.1:18765:127.0.0.1:8765 RDK_USER@RDK_IP
```

打开 <http://127.0.0.1:18765/>，核对 **RDK X5 / SocketCAN · can0 / 7/7 在线**。

## 默认机械配置

| 关节 | ID | 电机型号 | 零位姿态下转轴 | sign |
|---|---:|---|---|---:|
| J1 | 1 | HTDW-6036-02-DNE | Y，竖直 | +1 |
| J2 | 2 | HTDW-6036-02-DNE | Z，水平 | +1 |
| J3 | 3 | HTDW-5036-02-DNE | Y，竖直 | +1 |
| J4 | 4 | HTDW-4530-02-DNE | Z，水平 | −1 |
| J5 | 5 | HTDW-4530-02-DNE | Y，竖直 | +1 |
| J6 | 6 | HTDW-3532-02-DNE | Z，水平 | +1 |
| J7 | 7 | HTDW-3532-02-DNE | Z，水平 | +1 |

轴向及 J4 正方向来自本套装置的实物联调，其他装置需逐轴核对。连杆尺寸为示意，末端坐标不能用于精确运动控制。

## 文件与验证

- [USAGE.md](USAGE.md)：接线、改 ID、CAN、SSH、设零、标定、服务、测试和排障。
- [config.json](config.json)：当前七轴配置；[configs/](configs/) 保存初始模板。
- [deploy/](deploy/)：systemd 用户服务；[tests/](tests/)：协议、HTTP、零位及虚拟 CAN 测试。
- [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)：第三方组件和许可证说明。

开发期间完成七轴约 100 Hz/轴的实机联调及 24 项自动化测试。结果对应当时的硬件、固件和接线条件。

`config.zero.json` 为设备专属零位，已被 `.gitignore` 排除；个人部署记录、日志、缓存和供应商 PDF 不随源码发布。

采集服务默认不发送应用 CAN 指令，`enable-feedback.py` 仅设置周期反馈。高级参数 `--init-feedback` 会发送停止模式及 200 Hz 反馈配置，使用前阅读手册。

RDK 官方资料：<https://developer.d-robotics.cc/rdk_x_doc/RDK?v=3.5.0&p=RDK+X5>。
