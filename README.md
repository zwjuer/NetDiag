# NetInsight 网络故障诊断平台

NetInsight 是一个基于 FastAPI 和 Mininet 的网络故障诊断演示平台，用于复现故障、查看诊断证据和生成报告。

- **在线仿真**支持配置并注入链路或服务故障，可使用规则引擎或模型诊断。
- **离线回放**内置 7 个 NIKA 案例，展示历史观测、诊断时间线和引用证据。
- **深入报告**使用 35B 模型分析本轮诊断证据，可导出 Markdown 报告。

## 启动

已有 NetDiag-Ubuntu 环境时，在项目根目录打开 PowerShell：

```powershell
powershell -ExecutionPolicy Bypass -File .\Start-NetInsightCampus.ps1 -Mode Backend
```

首次安装时，在 Ubuntu 24.04 或 WSL2 Ubuntu 的项目根目录执行：

```bash
sudo apt update
sudo apt install -y python3-venv mininet openvswitch-switch dnsmasq-base iputils-ping dnsutils iperf3 curl
sudo service openvswitch-switch start
python3 -m venv .venv
.venv/bin/python -m pip install -r netinsight/requirements.txt
cp -n .env.example .env
cd netinsight
sudo env NETDIAG_INSTANCE=ni NETDIAG_REPORT_DIR=../reports NETDIAG_ENV_FILE=../.env \
  "$PWD/../.venv/bin/python" -m uvicorn server:app --host 127.0.0.1 --port 8019
```

启动后在本机打开 [NetInsight](http://127.0.0.1:8019)。

## 模型配置

- **8B · Qwen3-VL-8B-Instruct**（`qwen3-vl-8b-instruct`），用于初步诊断和选择检测工具。
- **35B · Qwen4-35B-A3B-FP8**（`qwen4-35b-a3b`），用于接续疑难诊断和生成深入报告。

规则引擎无需模型。运行模型诊断前，在根目录 `.env` 中填写相应模型的 vLLM 地址（含 `/v1`）、模型 ID，以及服务要求的 API Key。协同诊断需要 8B 和 35B 两个接口，深入报告需要 35B。连接检查可在 `netinsight/` 下运行 `NETDIAG_ENV_FILE=../.env ../.venv/bin/python cli.py check-models`。

源码和 NIKA 案例位于 `netinsight/`，运行时生成的记录和报告位于 `reports/`。
