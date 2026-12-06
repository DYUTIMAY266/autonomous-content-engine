<# 
.SYNOPSIS
    Content Engine V1 — Daily Scheduled Run Wrapper

.DESCRIPTION
    PowerShell wrapper for automated daily runs. Checks LiteLLM proxy health,
    executes the live workflow, logs timestamped stdout/stderr to logs/run_YYYY-MM-DD.log,
    and prints pipeline stats.

.EXAMPLE
    .\scripts\run_daily.ps1

.NOTES
    - Requires LiteLLM proxy running at http://127.0.0.1:4000
    - Requires uv and project dependencies installed
    - Logs directory is created automatically and gitignored
#>

param (
    [switch]$DryRun,
    [string]$LogDir = "logs",
    [string]$LiteLLMUrl = "http://127.0.0.1:4000"
)

# Ensure we're in the project root
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
$projectRoot = Split-Path -Parent $scriptDir
Set-Location $projectRoot

# Create logs directory if it doesn't exist
if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

# Timestamp for log file
$timestamp = Get-Date -Format "yyyy-MM-dd"
$logFile = Join-Path $LogDir "run_$timestamp.log"

# Function to write timestamped output to both console and log
function Write-Log {
    param([string]$Message, [string]$Level = "INFO")
    $time = Get-Date -Format "HH:mm:ss"
    $entry = "[$time] [$Level] $Message"
    Write-Host $entry
    Add-Content -Path $logFile -Value $entry
}

Write-Log "=== Content Engine V1 Daily Run Started ==="
Write-Log "Project root: $projectRoot"
Write-Log "Log file: $logFile"
Write-Log "Mode: $(if ($DryRun) { 'DRY-RUN' } else { 'LIVE' })"

# Check LiteLLM proxy health
Write-Log "Checking LiteLLM proxy at $LiteLLMUrl..."
$healthUrl = "$LiteLLMUrl/health/liveliness"
$modelsUrl = "$LiteLLMUrl/v1/models"
$proxyHealthy = $false

try {
    $response = Invoke-RestMethod -Uri $healthUrl -Method Get -TimeoutSec 10 -ErrorAction Stop
    if ($response.status -eq "ok") {
        $proxyHealthy = $true
        Write-Log "LiteLLM proxy health check: OK" "SUCCESS"
    }
}
catch {
    Write-Log "Health endpoint failed, trying /v1/models..." "WARN"
    try {
        $response = Invoke-RestMethod -Uri $modelsUrl -Method Get -TimeoutSec 10 -ErrorAction Stop
        if ($response.data) {
            $proxyHealthy = $true
            Write-Log "LiteLLM proxy models endpoint: OK" "SUCCESS"
        }
    }
    catch {
        Write-Log "LiteLLM proxy unreachable at $LiteLLMUrl" "ERROR"
        Write-Log "Please ensure LiteLLM proxy is running: `n  litellm --config litellm-config.yaml" "ERROR"
    }
}

if (-not $proxyHealthy -and -not $DryRun) {
    Write-Log "Aborting live run: LiteLLM proxy not healthy" "ERROR"
    exit 1
}

# Run the workflow
$workflowCmd = "uv run python -m src.graph.workflow"
if ($DryRun) {
    $workflowCmd += " --dry-run"
} else {
    $workflowCmd += " --live"
}

Write-Log "Executing: $workflowCmd"
Write-Log "--- WORKFLOW OUTPUT START ---"

# Capture stdout and stderr to log file while also showing in console
$startTime = Get-Date
try {
    $process = Start-Process -FilePath "cmd.exe" -ArgumentList "/c $workflowCmd" -NoNewWindow -Wait -RedirectStandardOutput "$logFile.stdout" -RedirectStandardError "$logFile.stderr" -PassThru
    
    # Read and display output
    if (Test-Path "$logFile.stdout") {
        Get-Content "$logFile.stdout" | ForEach-Object { Write-Log $_ }
    }
    if (Test-Path "$logFile.stderr") {
        Get-Content "$logFile.stderr" | ForEach-Object { Write-Log $_ "ERROR" }
    }
    
    $exitCode = $process.ExitCode
}
catch {
    Write-Log "Workflow execution failed: $_" "ERROR"
    $exitCode = 1
}
finally {
    $endTime = Get-Date
    $duration = $endTime - $startTime
    Write-Log "--- WORKFLOW OUTPUT END (Duration: $($duration.TotalSeconds) seconds) ---"
}

# Print stats regardless of workflow exit code
Write-Log "=== PIPELINE STATS ==="
$statsCmd = "uv run python -m src.cli stats"
Write-Log "Executing: $statsCmd"
try {
    $statsOutput = & cmd /c $statsCmd 2>&1
    $statsOutput | ForEach-Object { Write-Log $_ }
}
catch {
    Write-Log "Stats command failed: $_" "ERROR"
}

# Summary
if ($exitCode -eq 0) {
    Write-Log "Daily run completed successfully" "SUCCESS"
}
else {
    Write-Log "Daily run failed with exit code $exitCode" "ERROR"
}

Write-Log "=== Content Engine V1 Daily Run Finished ==="
exit $exitCode