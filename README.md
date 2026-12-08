# RFID 实验室耗材领用系统

课堂演示默认使用 1、2 号柜格，每格放一包贴有 13.56 MHz 标签的耗材。2 号节点支持 1～8 路天线，上位机按配置逐路盘点。学生刷 4 号节点的低频领用卡，在上位机选择在柜包装。上位机先盘点柜内标签、确认目标包装，再开柜一次。学生取走包装并关好柜门后点击复盘，系统按开柜前、关柜后的盘点结果判断包装是否被取走，扣减本地余额并记录流水。

低频领用账户的余额保存在上位机 SQLite。高频标签提供耗材 UID。既有卡片登记、流水和管理员审计作为历史记录保留。

## 功能

- 4 号低频节点按 `FF FF 0A` 读 125 kHz ID 卡，卡号保留完整 5 字节。
- 2 号多路高频节点按 `0x11FF` 选路，再用 `0x0201` / `0x0202` 读取柜格标签 UID。
- 管理员发低频卡、充值、启停卡、按柜格读取并绑定标签、查看待核对会话。
- 普通使用者读取自己的卡与可用余额、查看在柜包装、选择并领用一包。
- 领用会话持久化：开锁前占用金额，只发一次开锁；关柜复盘按同一会话结算一次。
- 区分明确无卡、单次漏读、选路失败和链路掉线；错拿、多拿、移格、开锁应答丢失和进程中断进入待核对。
- 使用 SQLite 保存卡台账、标签实例、领用会话、业务流水和管理员审计，支持导出 CSV。
- 管理员账号密码登录，管理操作保留审计；低频卡、流水和审计沿用同一套权限检查。

## 仓库结构

| 路径 | 内容 |
| --- | --- |
| [code/host](code/host/) | Python 上位机、Tkinter 界面、低频/高频/门禁协议、链路自检 |
| [课程设计报告](docs/RFID课程设计报告.md) | 当前方案、操作步骤和验收结果 |
| [code/simulator](code/simulator/) | 可独立启动的低频、高频和门禁 TCP 模拟节点 |
| [code/firmware](code/firmware/README.md) | 节点工程清单、协议和产物路径 |
| [code/firmware/hf_node](code/firmware/hf_node/) | 3 号单路高频节点的 Keil C51 工程 |
| [code/firmware/lock_node](code/firmware/lock_node/) | 12 号门禁节点的 Keil C51 工程，Modbus RTU 控制继电器 |
| [code/tools](code/tools/) | 串口调试和固件维护脚本 |
| [docs](docs/) | [课程设计报告](docs/RFID课程设计报告.md)、[设计计划](docs/课程设计计划.md)、[设计-1](docs/设计-1.md)、[设计-2](docs/设计-2.md)、[帧格式表](docs/帧格式表.md)和[课堂测试清单](docs/课堂测试清单.md) |

## 节点与固件

| 节点 | 用途 | 固件来源 | 上位机协议 |
| --- | --- | --- | --- |
| 4 号低频 | 读领用卡 | [lf_node](code/firmware/lf_node/)，基于实训 1 的只读版本 | 请求 `FF FF 0A`，应答 5 字节卡号或单字节 `FF` |
| 2 号多路高频 | 柜格盘点 | [hf_multi_node](code/firmware/hf_multi_node/)，基于实训 5 源码 | `0x11FF` 选路，回显 `AA BB 06 00 00 00 FF 11 通道 校验`；寻卡状态 20 为无标签，29 为射频异常 |
| 12 号门禁 | 开柜 | [lock_node](code/firmware/lock_node/) | Modbus `0x0078` 开锁、`0x0080` 配置 |
| 3 号单路高频 | 单格验证 | [hf_node](code/firmware/hf_node/) | `0x0201` / `0x0202`，寻卡状态 20 和 29 与多路节点一致 |

固件工程及 HEX 输出路径见 [节点固件说明](code/firmware/README.md)。仓库交付源码，真机联调前从当前工程生成 HEX。原版高频固件会把多种寻卡失败都回成状态 20，自动结算应使用可区分无标签和射频异常的版本。

串口统一为 `9600-8-N-1`，每个节点占一个 COM 口。Wi-Fi 模式只使用一个 AP，三个节点对上位机各提供一个 TCP 监听端口。课堂起始地址：

| 节点 | 地址 |
| --- | --- |
| 4 号低频 | `192.168.0.162:4001` |
| 2 号多路高频 | `192.168.0.160:4001` |
| 12 号门禁 | `192.168.0.166:4001` |
| 3 号单路高频（候选） | `192.168.0.161:4001` |

## 运行上位机

Windows 下双击项目根目录的 [start-host.cmd](start-host.cmd) 打开上位机。模拟联调时，也可以双击 [start-simulator.cmd](start-simulator.cmd)，在窗口内填好标签并点 **启动模拟**，再用上位机连接窗口给出的三个地址。

在仓库根目录运行以下命令。图形界面需要带 Tkinter 和 Tcl/Tk 的 Python 3。

```powershell
python code/host gui
```

窗口顶部填写低频、柜内高频和柜门锁三组地址或串口号，再点 **连接**。三条链路都返回有效应答后，程序把参数保存到 `code/host/config.ini`。Wi-Fi 模式填写 `IP:端口`；串口模式填写三个 COM 口。串口依赖：

```powershell
python -m pip install -r code/host/requirements.txt
```

首次运行时在 `code/host/data/` 创建本地台账。管理功能首次使用前，在仓库根目录运行：

```powershell
python code/host admin-init --user admin
```

## 课堂操作顺序

「耗材领用」页底部保留「刷新柜内盘点」「确认开柜」「关柜复盘」，耗材列表和顶部日志可以滚动。「终端管理」页在小窗口下可纵向滚动到底部的「耗材柜门锁」。

1. 管理员登录，在 **终端管理 → 发放低频领用卡** 读卡、填姓名学工号和初始余额。
2. 把贴好标签的包装放入柜格，在 **柜格标签入库** 选择耗材和柜格，点 **读取柜格标签**，确认 UID 后 **确认入库**。两个柜格各登记一包。
3. 退出管理，普通使用者在 **耗材领用** 点 **读取领用卡**，在在柜清单中选择一包，点 **确认开柜**。
4. 取走选中的包装，关好柜门，点 **关柜复盘**。只有目标柜格确认已空、目标标签未出现在其他格、其余柜格与开柜前一致时才扣款；未取物会取消并释放占用。
5. 出现错拿、多拿、移格、开锁应答丢失或程序中断时，会话进入 **待核对领用**。管理员现场核查后选择 **按原价结算** 或 **取消并释放**，并填写核对理由。

退回已领用的原包装时，管理员在 **柜内标签台账** 选中该包装，把它放回空柜格，选择退回柜格并填写原因，再点 **退回入库**。系统复盘确认 UID 后恢复库存并记录审计，原领用流水和账户余额照常保留。

## 命令行

```powershell
python code/host status
python code/host lf-card
python code/host items
python code/host inventory
python code/host borrow --tag 11111111
python code/host finish --session <会话编号>
python code/host sessions
python code/host issue --name 张三 --staff 20240101 --balance 20
python code/host recharge --amount 5
python code/host bind --goods 1 --slot 1
python code/host session-diff --session <会话编号>
python code/host review-session --session <会话编号> --settle --note "现场核对已取走" --adjust EEEEEEEE=missing
python code/host export --out 流水.csv
python code/host selftest
```

`borrow` 默认在开柜后等待回车再复盘；加 `--no-wait` 只开柜并打印会话编号，之后可在退出或重启后用 `finish --session` 复盘。`session-diff` 显示开柜前后逐格差异；`review-session` 的 `--adjust` 用 `UID=missing` 登记缺失、`UID=柜格` 接受错位，多个用逗号分隔。管理子命令会交互式读取管理员密码，未登录或密码错误时返回非零且不执行写入。

临时覆盖连接参数（写在子命令前面）：

```powershell
python code/host --serial status
python code/host --lf-ip 192.168.0.162:4001 --hf-ip 192.168.0.160:4001 status
python code/host --hf-mode single --hf-channels 1 status
python code/host --hf-mode multi --hf-channels "1,2" gui
python code/host --hf-mode multi --hf-channels "1,2,3,4,5,6,7,8" gui
```

需要长期启用八路时，在 `code/host/config.ini` 的 `[net]` 设置 `hf_mode = multi` 和 `hf_channels = 1,2,3,4,5,6,7,8`，然后重启上位机。命令行参数只覆盖本次运行。本机配置优先于程序的 1、2 路默认值。应在没有未结束领用会话时变更通道，关柜复盘会核对开柜时的通道集合与模式。

## 模拟与自测

不需要硬件即可跑完整业务：

```powershell
python code/host/netcheck.py --selftest
python code/host selftest
python code/host/rfid_proto.py
python code/host/lock_proto.py
python code/host/lf_proto.py
```

`netcheck.py --selftest` 覆盖低频卡号、按柜格盘点、正常领用、余额不足、未取物、错拿、多拿、移格、单次漏读、链路掉线、开锁应答丢失、重启恢复、重复复盘、约束、权限、旧库迁移和旧配置读取。

启动独立模拟节点（默认低频 `4103`、高频 `4101`、门禁 `4102`）：

```powershell
python code/simulator
python code/simulator --gui
python code/simulator --lf-uid A1B2C3D4E5 --slot1 11111111 --slot2 22222222
```

模拟窗口可分别放入或取出 1、2 号柜格标签。「低频应答状态」可在启动前设置，也可在运行时即时切换。以下命令固定使用两格，便于复现课堂清单：

```powershell
python code/host --tcp --lf-ip 127.0.0.1:4103 --hf-ip 127.0.0.1:4101 --lock-ip 127.0.0.1:4102 --hf-mode multi --hf-channels "1,2" gui
```

模拟器的开锁计数沿用门禁节点 `0x0081`，可在 **终端管理 → 耗材柜门锁** 刷新查看。

## 真机验收状态

已完成模拟节点和临时数据库验证，覆盖 R1–R7 的复现步骤：跨进程恢复与开柜、柜格集合缩减、连续射频异常、有会话或余额的删卡、会话期间手动开柜与入库、多拿后人工核对、开锁应答寄存器不符。真机尚未在本仓库执行，以下项目需要在课堂实验箱上逐项记录：低频实际卡号与无卡现象、两个高频通道的实际 UID 与读距、R3 整改固件的 20/29 样帧、门禁开锁计数、串口和 Wi-Fi 实际地址。验收记录填写在 [课堂测试清单](docs/课堂测试清单.md) 的「真机验收记录」一节。
