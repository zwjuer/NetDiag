# NetInsight 网络故障诊断平台

当前源码、前端、测试和 NIKA 回放资料位于 [netinsight](netinsight/README.md)。模型连接使用根目录的 .env，配置模板是 .env.example，实验及运行记录位于 reports。

在 Windows PowerShell 启动服务

```powershell
wsl -d NetDiag-Ubuntu -u root --cd 'E:\研究生work\计网\netinsight' -- env NETDIAG_INSTANCE=ni NETDIAG_REPORT_DIR=../reports NETDIAG_ENV_FILE=../.env python3 -m uvicorn server:app --host 127.0.0.1 --port 8015
```

浏览器访问 http://127.0.0.1:8015。已通过 SSH 转发配置的模型需要相应的隧道在线。
