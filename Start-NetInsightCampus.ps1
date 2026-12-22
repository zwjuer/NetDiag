param(
    [ValidateSet('Backend')]
    [string]$Mode = 'Backend',
    [string]$Distro = 'NetDiag-Ubuntu'
)

$ErrorActionPreference = 'Stop'
$project = Join-Path $PSScriptRoot 'netinsight'
$labInstance = 'c' + [guid]::NewGuid().ToString('N').Substring(0,4)
$launch = @('-d',$Distro,'-u','root','--cd',$project,'--','env','-u','NETDIAG_CAMPUS_HOSTS',
    "NETDIAG_INSTANCE=$labInstance",'NETDIAG_REPORT_DIR=../reports','NETDIAG_ENV_FILE=../.env','PYTHONDONTWRITEBYTECODE=1',
    'python3','-m','uvicorn','server:app','--host','127.0.0.1','--port','8019','--no-proxy-headers')
& wsl.exe @launch
exit $LASTEXITCODE
