# 网络故障诊断平台

主动诊断新版位于 active-workspace，通过 http://127.0.0.1:8012 使用。新版会按症状选择真实检测工具、根据证据调整计划，并支持带反馈重新诊断和导出分析报告。启动方式见 active-workspace/README.md。端口 8000 保留原有仿真实验。

项目在独立 Linux 实验环境中使用 Mininet 与 Open vSwitch 搭建 4 主机、3 交换机拓扑。诊断通过虚拟节点内的 ping、dig、curl 取得真实观测，也支持骨干链路接口状态和 iperf3 带宽探测。Web、CLI 与评测使用同一个入口。每次运行结束后销毁故障实例，再建一个正常拓扑验证服务恢复。

## 本机已配置的环境

已安装专用 WSL2 发行版 NetDiag-Ubuntu（Ubuntu 24.04.5 LTS），含 Mininet 2.3.0、Open vSwitch 3.3.9、NetEm 和检测工具。从 Windows PowerShell 运行下列命令。项目仍在 E 盘，通过 WSL 访问同一份源码。

```powershell
wsl -d NetDiag-Ubuntu -u root --cd 'E:\研究生work\计网' -- python3 web.py
```

在 Windows 浏览器打开 http://127.0.0.1:8000，结束时在终端按 Ctrl+C。也可先停掉 Web，再将命令末尾的 web.py 替换为 cli.py smoke 复测规则诊断。

## 其他 Linux 环境的安装与验收

把目录复制到独立 Ubuntu VM，进入项目根目录。安装系统依赖并先检查 Mininet。

```bash
sudo apt update
sudo apt install mininet openvswitch-switch iproute2 iputils-ping curl dnsutils dnsmasq-base ethtool iperf3
sudo mn --switch ovsbr --test pingall
python3 -m unittest -v
sudo python3 cli.py smoke
sudo python3 web.py
```

在 VM 中打开 http://127.0.0.1:8000。先选 rules 和 web_error-1，检查 ping 通、HTTP 失败及 baseline_restored。用 Ctrl+C 停止。Web 只在专用仿真 VM 的回环地址运行。CLI 和 Web 避免同时运行，因为它们使用同名虚拟节点。

## 工作台操作

在「故障注入」页选择故障类型、虚拟位置和参数，加入清单。点击「注入并保持」后，Mininet 中的故障立即生效，可返回工作台启动诊断，或用不同策略对同一现场重复诊断。工作台不会把注入标签交给模型，结果出来后才可展开类型和位置对照。注入标签单独保存在 reports/labels，诊断记录保存在 reports/runs。用注入页的「恢复并复测」清除故障并验证 DNS 与 HTTP 基线。自定义场景支持最多四处，每处一条故障。

- 在诊断工作台选择故障、实例和策略后启动。时间线显示实际的基线、注入、工具探测和恢复阶段。点击拓扑节点可看 IP 与邻接，探测经过的路径和最终定位会高亮。
- 点击证据行展开真实命令输出。诊断结束后可在运行记录回看，也可使用页面导出按钮下载 JSON。记录保存到 reports/runs。
- 实验评测读取既有的代表场景实测和批量评测结果。没有完成四策略评测时，页面显示待测状态。模型地址和 ID 未配置时可用规则引擎。
- 旧版 POST /api/run 仍可同步调用。新版界面用 POST /api/runs 启动，并轮询 GET /api/runs/{id}。同一时间只运行一个实验。

## vLLM

把 .env.example 复制为 .env，填写两个部署的 Base URL（含 /v1）和模型 ID，按需填密钥。在 VM/仿真服务所在网络执行 python3 cli.py check-models。两个服务均可调用后，在网页选择 adaptive，或在停止 Web 后运行以下命令。

```bash
sudo python3 cli.py benchmark
sudo python3 cli.py benchmark --full
```

前者运行六个代表场景共 24 次，后者运行全部配置。当前场景为六类各五个编号：丢包和延迟使用不同位置及强度，链路中断在两条链路间轮换，服务故障和正常类为重复试验。评测按规则、仅 7B、仅 30B、协同分组，生成 reports 下的原始 JSONL 和汇总 CSV；总结时用各组完成数与故障场景数作为对应准确率分母，并列出 unknown 和环境失败。模型缺配置时先用 rules 验收。

## 本次验证范围

本机 WSL2 已通过 Mininet pingall 与项目规则诊断验收。正常对照和五类代表场景的类型、位置与恢复检查通过。Windows 访问网页的真实运行接口也完成了这六项测试，原始结果见 reports/wsl-smoke-2026-12-07.jsonl。模型切换单元测试使用模拟回复。真实 vLLM 请求与四组评测需补齐两个服务的地址和模型 ID 后运行。课堂演示先展示 Web 服务故障的证据与恢复，再展示真实协同运行中的切换事件和继承的观测。
