# Checks that Ollama and the local AI models Jarvis uses are ready, and fetches what is missing.
# Run by the installer (and safe to run again any time):
#   powershell -ExecutionPolicy Bypass -File setup-ollama.ps1
$ErrorActionPreference = "Continue"
$Host.UI.RawUI.WindowTitle = "Jarvis - local AI setup"

function Say($text, $color = "Gray") { Write-Host $text -ForegroundColor $color }
function Ask($question) {
    $answer = Read-Host "$question [Y/n]"
    return ($answer -eq "" -or $answer -match "^[Yy]")
}

Say ""
Say " Jarvis local AI setup" "Cyan"
Say " =====================" "Cyan"
Say ""

# ---- which models Jarvis is set to use (its settings file, else the defaults)
$models = [ordered]@{ "talk_model" = "qwen3.5:4b"; "agent_model" = "gemma4:12b"; "deep_model" = "qwen3.8:27b" }
$config = Join-Path $env:LOCALAPPDATA "Jarvis\config.toml"
if (Test-Path $config) {
    foreach ($line in Get-Content $config) {
        foreach ($key in @($models.Keys)) {
            if ($line -match "^\s*$key\s*=\s*`"([^`"]+)`"") { $models[$key] = $Matches[1] }
        }
    }
}
$jobs = @{ "talk_model" = "conversation"; "agent_model" = "desktop tasks"; "deep_model" = "deep thinking" }

# ---- 1. Ollama installed?
$ollama = (Get-Command ollama -ErrorAction SilentlyContinue).Source
if (-not $ollama) {
    $guess = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
    if (Test-Path $guess) { $ollama = $guess }
}
if (-not $ollama) {
    Say " Ollama is not installed. Jarvis needs it to run its AI models on this PC." "Yellow"
    if (Ask " Install Ollama now with winget?") {
        winget install --id Ollama.Ollama -e --accept-package-agreements --accept-source-agreements
        $guess = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
        if (Test-Path $guess) { $ollama = $guess }
    }
    if (-not $ollama) {
        Say " Install Ollama from https://ollama.com/download , then run this again from the Start menu" "Yellow"
        Say " (Jarvis > Set up local AI). Built-in voice commands work without it." "Yellow"
        Read-Host " Press Enter to close"
        exit 0
    }
}
Say " [ok] Ollama: $ollama" "Green"

# ---- 2. Ollama running?
function Tags {
    try { return (Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 3).models.name } catch { return $null }
}
$have = Tags
if ($null -eq $have) {
    Say " Starting Ollama ..."
    $app = Join-Path (Split-Path $ollama) "ollama app.exe"
    if (Test-Path $app) { Start-Process $app } else { Start-Process $ollama -ArgumentList "serve" -WindowStyle Hidden }
    for ($i = 0; $i -lt 30 -and $null -eq $have; $i++) { Start-Sleep -Seconds 1; $have = Tags }
}
if ($null -eq $have) {
    Say " Ollama did not start. Open Ollama from the Start menu, then run this again." "Red"
    Read-Host " Press Enter to close"
    exit 1
}
Say " [ok] Ollama is running" "Green"

# ---- 3. The three models
$missing = @()
foreach ($key in $models.Keys) {
    $name = $models[$key]
    $found = $have | Where-Object { $_ -eq $name -or $_ -eq "$name`:latest" }
    if ($found) { Say " [ok] $name  ($($jobs[$key]))" "Green" } else { Say " [  ] $name  ($($jobs[$key])) is not downloaded" "Yellow"; $missing += $name }
}
if ($missing.Count -gt 0) {
    Say ""
    Say " Missing models are a large one-time download (the 4B model is about 3 GB, 12B about 8 GB, 27B about 17 GB)."
    foreach ($name in $missing) {
        if (Ask " Download $name now?") {
            & $ollama pull $name
            if ($LASTEXITCODE -ne 0) { Say " Could not download $name. Check the name in Jarvis Settings > Intelligence." "Red" }
        }
    }
}

# ---- 4. Advice on the context size
Say ""
Say " Tip: Jarvis asks Ollama for a 16K context itself. In the Ollama app's Settings, a context slider" "Gray"
Say " of 32K or less keeps the models fully on the graphics card, so they stay fast." "Gray"
Say ""
Say " Done. Start Jarvis and say: Jarvis, what can you do?" "Cyan"
Read-Host " Press Enter to close"
