param(
    [switch]$Publish,
    [string]$TrustedOrgs = "org_demo",
    [int]$BackendPort = 8000,
    [int]$N8nPort = 5678
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$BackendDir = Join-Path $RepoRoot "FULL_CODE\backend-trueclaim"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"
$N8nFolder = Join-Path $RepoRoot ".n8n-local"
$BackendStdoutLog = Join-Path $N8nFolder "backend.stdout.log"
$BackendStderrLog = Join-Path $N8nFolder "backend.stderr.log"

function Test-TcpPortInUse {
    param([int]$Port)
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        if ($async.AsyncWaitHandle.WaitOne(250)) {
            try {
                $client.EndConnect($async)
                return $true
            } catch {
                return $false
            }
        }
        return $false
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

if (-not (Test-Path (Join-Path $BackendDir ".env"))) {
    throw "Missing $BackendDir\.env. Copy .env.example to .env and configure your keys first."
}
if (-not (Test-Path $PythonExe)) {
    throw "Missing backend virtual environment at $PythonExe. Create the venv and install requirements.txt first."
}
if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
    throw "Node.js ('node') was not found on PATH."
}
if (-not (Get-Command n8n -ErrorAction SilentlyContinue)) {
    throw "n8n CLI ('n8n') was not found on PATH."
}
if (-not $env:N8N_STAGE2_WEBHOOK_SECRET) {
    throw "Set `$env:N8N_STAGE2_WEBHOOK_SECRET (at least 12 chars) before starting Stage-2 n8n orchestration."
}
if ($Publish -and $env:N8N_STAGE2_WEBHOOK_SECRET.Trim().Length -lt 12) {
    throw "Cannot run with -Publish when `$env:N8N_STAGE2_WEBHOOK_SECRET is shorter than 12 characters."
}
if (-not $env:N8N_ENCRYPTION_KEY) {
    Write-Host "N8N_ENCRYPTION_KEY not set; n8n will persist/reuse its local config key inside $N8nFolder."
}

if (Test-TcpPortInUse -Port $BackendPort) {
    throw "Port $BackendPort is already in use by an existing process. Stop the existing server or pass -BackendPort <port>."
}
if (Test-TcpPortInUse -Port $N8nPort) {
    throw "Port $N8nPort is already in use by an existing process. Stop the existing n8n instance or pass -N8nPort <port>."
}

New-Item -ItemType Directory -Force -Path $N8nFolder | Out-Null
$env:N8N_USER_FOLDER = $N8nFolder
$env:N8N_BACKEND_BASE_URL = "http://127.0.0.1:$BackendPort"
$env:N8N_TRUSTED_ORGANIZATION_IDS = $TrustedOrgs
$env:N8N_DIAGNOSTICS_ENABLED = "false"
$env:N8N_PERSONALIZATION_ENABLED = "false"
$env:N8N_BLOCK_ENV_ACCESS_IN_NODE = "true"
if ($Publish) {
    $env:N8N_AUTO_PUBLISH_STAGE2 = "true"
}

Write-Host "Provisioning Stage-2 workflow into $N8nFolder..."
node (Join-Path $RepoRoot "scripts\provision_n8n.mjs")
if ($LASTEXITCODE -ne 0) {
    throw "n8n workflow provisioning failed (exit code $LASTEXITCODE)."
}

Write-Host "Starting FastAPI backend on http://127.0.0.1:$BackendPort and n8n on http://127.0.0.1:$N8nPort..."
$BackendProc = Start-Process -FilePath $PythonExe `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "$BackendPort" `
    -WorkingDirectory $BackendDir `
    -RedirectStandardOutput $BackendStdoutLog `
    -RedirectStandardError $BackendStderrLog `
    -PassThru

try {
    $Healthy = $false
    for ($i = 0; $i -lt 30; $i++) {
        if ($BackendProc.HasExited) {
            $errTail = if (Test-Path $BackendStderrLog) { (Get-Content $BackendStderrLog -Tail 30) -join "`n" } else { "(no stderr captured)" }
            $outTail = if (Test-Path $BackendStdoutLog) { (Get-Content $BackendStdoutLog -Tail 20) -join "`n" } else { "" }
            throw "FastAPI backend exited prematurely (code $($BackendProc.ExitCode)).`n$errTail`n$outTail"
        }
        Start-Sleep -Seconds 1
        try {
            $Resp = Invoke-RestMethod -Uri "http://127.0.0.1:$BackendPort/health" -TimeoutSec 2
            if ($Resp.status -eq "ok") {
                $Healthy = $true
                break
            }
        } catch {
            continue
        }
    }
    if (-not $Healthy) {
        $errTail = if (Test-Path $BackendStderrLog) { (Get-Content $BackendStderrLog -Tail 30) -join "`n" } else { "(no stderr captured)" }
        throw "FastAPI backend failed health check on http://127.0.0.1:$BackendPort/health within 30s.`n$errTail"
    }
    Write-Host "FastAPI healthy (PID $($BackendProc.Id)). Launching n8n on http://127.0.0.1:$N8nPort (Ctrl+C to stop)..."
    n8n start --port $N8nPort
    if ($LASTEXITCODE -ne 0) {
        throw "n8n exited with non-zero code $LASTEXITCODE."
    }
} finally {
    if ($BackendProc -and -not $BackendProc.HasExited) {
        Write-Host "Stopping FastAPI backend (PID $($BackendProc.Id))..."
        Stop-Process -Id $BackendProc.Id -Force -ErrorAction SilentlyContinue
        $BackendProc.WaitForExit(3000) | Out-Null
    }
}
