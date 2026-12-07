# RFID 实验室耗材领用系统

本项目使用 M1 卡作为电子钱包。学生刷卡并选择耗材后，上位机检查卡片登记状态和余额，扣款成功后向门禁节点发送开锁指令，并记录领用流水。

## 功能

- 支持发卡、登记持卡人、查询卡内余额和充值。
- 按预设单价扣款并开锁，余额不足时拒绝领用。
- 读取和设置开锁时长，查询及清零开锁次数。
- 使用 SQLite 保存卡片、耗材目录和流水，支持导出 CSV。

## 仓库结构

| 路径 | 内容 |
| --- | --- |
| [code/host](code/host/) | Python 上位机、Tkinter 界面、通信协议、节点模拟器和链路自检工具 |
| [code/firmware/hf_node](code/firmware/hf_node/) | 3 号高频读卡节点的 Keil C51 工程 |
| [code/firmware/lock_node](code/firmware/lock_node/) | 12 号门禁节点的 Keil C51 工程，通过 Modbus RTU 控制继电器 |
| [code/tools](code/tools/) | 串口调试和固件维护脚本 |
| [docs](docs/) | [课程设计报告](docs/RFID课程设计报告.md)、[设计计划](docs/课程设计计划.md)、[帧格式表](docs/帧格式表.md)和[课堂测试清单](docs/课堂测试清单.md) |

## 运行上位机

在仓库根目录运行以下命令。图形界面需要带 Tkinter 和 Tcl/Tk 的 Python 3。窗口默认使用模拟节点，可以在没有实验硬件的情况下演示发卡、充值和领用。

```powershell
python code/host/start.py gui
```

连接真机时，编辑 [config.ini](code/host/config.ini)，启动程序后点 **连真机**。

| 连接方式 | 设置 |
| --- | --- |
| Wi-Fi | 电脑与 12 号网卡加入 3 号网卡建立的热点，两块网卡启用 TCP 服务器。设置 `[net]` 下的 `mode = wifi`，并将 `hf_host` 和 `lock_host` 分别填为读卡节点和门禁节点的实际 `IP:端口`。 |
| 有线串口 | 安装 `pyserial`，设置 `[net]` 下的 `mode = serial`，在 `[port]` 中填写两个节点对应的 COM 口。串口参数为 `9600-8-N-1`。 |

有线串口模式所需的依赖可用以下命令安装。Wi-Fi 和模拟模式使用 Python 标准库。

```powershell
python -m pip install -r code/host/requirements.txt
```

首次运行时，程序会在 `code/host/data/` 下创建本地台账。联调时可以用以下命令查看生效的网络配置，或运行本机 TCP 模拟自测。

```powershell
python code/host/netcheck.py --scan
python code/host/netcheck.py --selftest
```
