# Volya + Qwen4 на локальном Strata (GTX 1070). Запускать из папки, в которой нужно работать.
# Аргументы передаются в volya.py: .\run-qwen4.ps1 -p "задача"   или   .\run-qwen4.ps1 -c
$base = "http://127.0.0.1:8094/v1"
try { $null = Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 "$base/models" }
catch {
    Write-Host "Strata не отвечает на 8094. Сначала запустите: C:\Users\term-17\projects\1070\serve-strata.ps1"
    exit 1
}
$env:VOLYA_BASE_URL = $base
$env:PYTHONIOENCODING = "utf-8"
python "$PSScriptRoot\volya.py" @args
