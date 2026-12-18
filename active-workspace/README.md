# 主动故障诊断工作台

本地地址 http://127.0.0.1:8012。该版本使用独立命名的 Mininet 拓扑，原端口 8000 的实验现场可保留。注入和恢复操作各自只作用于所在工作台的拓扑。

在 Windows PowerShell 启动

```powershell
wsl -d NetDiag-Ubuntu -u root --cd 'E:\研究生work\计网\active-workspace' -- env NETDIAG_INSTANCE=nda NETDIAG_PORT=8012 NETDIAG_ENV_FILE=../.env NETDIAG_REPORT_DIR=../reports python3 web.py
```

模型设置使用项目根目录的 .env。在故障注入页配置网络后，回工作台填写故障现象并启动，拓扑和探测过程会随诊断展开。诊断自动连接已注入的实验网络，未注入时检查正常基线。填好 vLLM 地址和模型 ID 后会自动选用可用的模型策略，也可展开策略设置调整。实验拓扑里 h3 提供 DNS，h4 提供 HTTP。模型逐轮选择受限的检测工具，依据本轮实测数据得出结论。手动反馈会开启一次新的探测，旧结果只作为线索。建议的恢复操作由用户在故障注入页确认并复测。时间线和故障分析报告可回看、导出。

两版共用项目 reports。规则策略可在模型未配置时运行，模型主动规划和按反馈重新规划需配置对应的 vLLM。
