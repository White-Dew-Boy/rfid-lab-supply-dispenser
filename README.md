# RFID 实验室耗材领用课程设计

| 目录 | 内容 |
| --- | --- |
| [code/host](code/host/) | 改进版 Python 上位机，支持 Wi‑Fi、串口和模拟。配置与本地台账随上位机目录保存。 |
| [code/firmware](code/firmware/) | 3 号高频读卡节点和 12 号门禁节点的 Keil 工程。 |
| [code/tools](code/tools/) | 串口测试和固件调试工具。部分历史脚本含原开发电脑的绝对路径，运行前需检查。 |
| [docs](docs/) | 课程设计报告、设计计划、帧格式表和课堂测试清单。文档内的实验记录保留了当时使用的路径和命令。 |
| [release](release/) | 可直接带到实验室使用的 Windows x64 免安装包。 |
| [archive](archive/) | 原压缩包解压快照、旧版上位机和原本地开发环境。 |

## 启动改进版上位机

- 实验室电脑没有 Python 时，完整解压 [Windows x64 免安装包](release/RFID-Host-Windows-x64.zip)，双击 `RFID-Host.exe`。
- 从源码运行时，在工作区根目录执行 `python code/host/start.py gui`。
- 连接真机前，电脑先加入 3 号网卡建立的热点，再在所用版本的 `config.ini` 中确认 `hf_host` 和 `lock_host` 指向对应节点的实际地址，启动后点「连真机」。
