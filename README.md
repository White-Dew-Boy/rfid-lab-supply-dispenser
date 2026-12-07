# RFID 实验室耗材领用系统

本项目使用 M1 卡作为电子钱包。学生刷卡并选择耗材后，上位机检查卡片登记状态和余额，扣款成功后向门禁节点发送开锁指令，并记录领用流水。

## 功能

- 支持发卡、登记持卡人、查询卡内余额和充值。
- 按预设单价扣款并开锁，余额不足时拒绝领用。
- 读取和设置开锁时长，查询及清零开锁次数。
- 使用 SQLite 保存卡片、耗材目录和流水，支持导出 CSV。
- 管理员登录后可发卡、充值、管理卡台账和业务流水，管理操作保留审计记录。

## 仓库结构

| 路径 | 内容 |
| --- | --- |
| [code/host](code/host/) | Python 上位机、Tkinter 界面、通信协议和链路自检工具 |
| [code/simulator](code/simulator/) | 可独立启动的高频读卡和门禁 TCP 模拟节点 |
| [code/firmware/hf_node](code/firmware/hf_node/) | 3 号高频读卡节点的 Keil C51 工程 |
| [code/firmware/lock_node](code/firmware/lock_node/) | 12 号门禁节点的 Keil C51 工程，通过 Modbus RTU 控制继电器 |
| [code/tools](code/tools/) | 串口调试和固件维护脚本 |
| [docs](docs/) | [课程设计报告](docs/RFID课程设计报告.md)、[设计计划](docs/课程设计计划.md)、[上位机权限设计](docs/设计-1.md)、[帧格式表](docs/帧格式表.md)和[课堂测试清单](docs/课堂测试清单.md) |

## 运行上位机

在仓库根目录运行以下命令。图形界面需要带 Tkinter 和 Tcl/Tk 的 Python 3。窗口启动后等待连接节点。

```powershell
python code/host gui
```

在窗口里填写节点地址或串口号，再点 **连接**。读卡器和柜门锁都返回有效应答后，程序将本次参数保存到本机的 `code/host/config.ini`，下次启动时会自动填入。首次启动时如果文件不存在，界面会先填入内置默认值。要修改地址，先点 **断开**。

| 连接方式 | 设置 |
| --- | --- |
| Wi-Fi | 电脑与 12 号网卡加入 3 号网卡建立的热点，两块网卡启用 TCP 服务器。设置 `[net]` 下的 `mode = wifi`，并将 `hf_host` 和 `lock_host` 分别填为读卡节点和门禁节点的实际 `IP:端口`。 |
| 有线串口 | 安装 `pyserial`，设置 `[net]` 下的 `mode = serial`，在 `[port]` 中填写两个节点对应的 COM 口。串口参数为 `9600-8-N-1`。 |

有线串口模式所需的依赖可用以下命令安装。TCP 连接使用 Python 标准库。

```powershell
python -m pip install -r code/host/requirements.txt
```

首次运行时，程序会在 `code/host/data/` 下创建本地台账。上位机默认进入普通模式，可刷卡查询余额和领用。首次使用管理功能前，在仓库根目录运行以下命令，按提示设置密码，再用窗口中的 **管理员登录** 进入管理模式。

```powershell
python code/host admin-init --user admin
```

管理员可以在 **领用卡管理** 删除选中的卡登记，也可以在 **操作记录 → 业务记录** 删除选中的记录。删除卡登记时有待核对的写入需先完成核对。删除业务记录会更新列表、汇总和之后的 CSV 导出。两种删除都只操作本地台账，卡内余额不会变化，管理员操作记录中可查看删除记录。

联调时可查看生效的网络配置，或运行使用临时台账的模拟自测。

```powershell
python code/host/netcheck.py --scan
python code/host/netcheck.py --selftest
python code/host selftest
```

## 独立运行模拟节点

在仓库根目录运行以下命令，打开模拟节点窗口。可设置卡号、卡片状态和端口，再点 **启动模拟**。窗口会显示供上位机填写的两个地址。

```powershell
python code/simulator --gui
```

也可以在终端直接启动模拟节点。默认只监听本机的 `4101`（高频）和 `4102`（门禁）端口。

```powershell
python code/simulator
```

另开一个终端启动上位机并连接模拟节点。命令行参数临时覆盖节点地址，端口以模拟器实际显示为准。

```powershell
python code/host --tcp --hf-ip 127.0.0.1:4101 --lock-ip 127.0.0.1:4102 gui --real
```

启动模拟器时可用 `--uid` 指定 8 位十六进制卡号，默认卡号为 `6920C896`。加 `--card blank` 可用钱包未初始化的卡测试首次发卡，加 `--card absent` 可模拟天线上无卡。

```powershell
python code/simulator --uid E9BBBE96 --card blank
```

默认模拟卡的卡内余额为 20 元。管理员登录后，在 **终端管理 → 发放领用卡** 读取待发放卡，填写持卡人信息和初始余额，再确认发卡。重新启动模拟器会重置模拟卡和门禁状态，本地台账仍保留已登记的 UID。
