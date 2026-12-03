# Windows PowerShell 5.1 or later. Keep the UTF-8 BOM for localized messages.
$ErrorActionPreference = 'Stop'
$launchArgs = $args
$project = Split-Path -Parent $PSScriptRoot
$entry = Join-Path $project 'start.py'

function Test-Python([string]$candidate) {
    if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) { return $false }
    try {
        & $candidate -I -c 'import sys; sys.exit(sys.version_info[:2] < (3, 10))' *> $null
        return $LASTEXITCODE -eq 0
    } catch { return $false }
}

function Find-Python {
    $env:PYTHON_MANAGER_AUTOMATIC_INSTALL = 'false'
    $venv = Join-Path $project '.venv\Scripts\python.exe'
    if (Test-Python $venv) { return $venv }
    $aliasDir = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Microsoft\WindowsApps'
    foreach ($command in Get-Command python.exe,python3.exe -CommandType Application -All -ErrorAction SilentlyContinue) {
        # The Store placeholder can open an interactive installation prompt.
        if ((Split-Path -Parent $command.Source) -ne $aliasDir -and (Test-Python $command.Source)) {
            return $command.Source
        }
    }
    $launcher = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue
    if ($launcher) {
        # Listing installations also works when only the py launcher is present.
        try { $installs = & $launcher.Source -0p 2>$null } catch { $installs = @() }
        foreach ($line in $installs) {
            if ($line -match '((?:[A-Za-z]:\\|\\\\).+?\.exe)(?:\s+\*)?\s*$') {
                $candidate = $Matches[1]
                if (Test-Python $candidate) { return $candidate }
            }
        }
    }
}

function Get-ManagedPython {
    $runtime = Join-Path $project '.workboard-runtime'
    $env:WORKBOARD_MANAGED_PYTHON = '1'
    $env:UV_NO_CONFIG = '1'
    $env:UV_NO_MODIFY_PATH = '1'
    $env:UV_PYTHON_INSTALL_BIN = '1'
    $env:UV_PYTHON_INSTALL_REGISTRY = '0'
    $env:UV_CACHE_DIR = Join-Path $runtime 'uv-cache'
    $env:UV_PYTHON_CACHE_DIR = Join-Path $runtime 'python-cache'
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $runtime 'python'
    $env:UV_PYTHON_BIN_DIR = Join-Path $runtime 'bin'
    $python = Join-Path $env:UV_PYTHON_BIN_DIR 'python3.12.exe'
    if (Test-Python $python) { return $python }

    $version = '0.13.10'
    $uv = Join-Path $runtime "uv-$version.exe"
    [Console]::Error.WriteLine('正在准备工作台专用 Python，首次下载需要网络连接。')
    if (-not (Test-Path -LiteralPath $uv -PathType Leaf)) {
        $scratch = Join-Path $runtime ('.install-' + [Guid]::NewGuid().ToString('N'))
        [void][IO.Directory]::CreateDirectory($scratch)
        try {
            $installer = Join-Path $scratch 'uv-installer.ps1'
            $url = "https://github.com/astral-sh/uv/releases/download/$version/uv-installer.ps1"
            [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
            Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $installer
            $hash = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash
            if ($hash -ne '5b8e12d392c80cd6ccf0f758b71fa82fe6f5e0dead5871dc94e96afc44876269') {
                throw 'uv 安装程序的 SHA-256 校验失败，请检查下载后重试。'
            }
            $env:UV_UNMANAGED_INSTALL = Join-Path $scratch 'bin'
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $installer | Out-Host
            if ($LASTEXITCODE -ne 0) { throw '下载或安装 uv 失败，请检查网络连接后重试。' }
            try {
                [IO.File]::Move((Join-Path $env:UV_UNMANAGED_INSTALL 'uv.exe'), $uv)
            } catch [IO.IOException] {
                if (-not (Test-Path -LiteralPath $uv -PathType Leaf)) { throw }
            }
        } finally {
            Remove-Item Env:UV_UNMANAGED_INSTALL -ErrorAction SilentlyContinue
            Remove-Item -LiteralPath $scratch -Recurse -Force
        }
    }
    & $uv --quiet python install --no-registry 3.12 | Out-Host
    if ($LASTEXITCODE -ne 0 -or -not (Test-Python $python)) { throw '工作台专用 Python 安装失败，请检查网络与项目目录写入权限后重试。' }
    return $python
}

try {
    Set-Location -LiteralPath $project
    $python = if ($env:WORKBOARD_MANAGED_PYTHON -ne '1') { Find-Python }
    if (-not $python) { $python = Get-ManagedPython }
    & $python $entry @launchArgs
    exit $LASTEXITCODE
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
