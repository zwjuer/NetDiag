# NetInsight 智能网络运维平台

基于现有主动诊断项目二次开发。FastAPI 复用 Mininet 仿真、主动工具调用、证据校验、规则式大小模型接续和报告保存。交互拓扑使用 Cytoscape.js（MIT 授权），界面借鉴 Lattice 的监控布局。

在 Ubuntu/WSL 安装 requirements.txt 中的 Python 依赖后，以具备 Mininet 权限的账号在本目录启动一份 Uvicorn 进程。可使用如下启动参数。

    NETDIAG_INSTANCE=ni NETDIAG_REPORT_DIR=../reports NETDIAG_ENV_FILE=../.env python3 -m uvicorn server:app --host 127.0.0.1 --port 8015

在线拓扑使用 6 台交换机和 4 台主机。先在故障仿真页配置类型和位置，再到智能诊断填写症状。实验评测读取 reports 下已有的真实记录和评测 CSV。

离线回放导入命令为 python3 import_nika.py /path/case.json。文件必须有 name、source（原始 NIKA 采集链接）、observations（每条含 id、tool、output）及可选 topology。采集时保留原始输出，勿将参考答案和标签放入 observations。此版本不会用自造记录填充 NIKA 或模型评测页面。
