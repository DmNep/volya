# Volya + Qwen4 на локальном Strata (GTX 1070). Запускать из папки, в которой нужно работать.
# Аргументы передаются в volya: .\run-qwen4.ps1 -p "задача"   или   .\run-qwen4.ps1 -c
$base = "http://127.0.0.1:8094/v1"
try { $null = Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 "$base/models" }
catch {
    Write-Host "Strata не отвечает на 8094. Сначала запустите: C:\Users\term-17\projects\1070\serve-strata.ps1"
    exit 1
}
$env:VOLYA_BASE_URL = $base
$env:PYTHONIOENCODING = "utf-8"
# запуск из репозитория без установки; копия скрипта в другой папке берёт пакет из репозитория
$repo = if (Test-Path "$PSScriptRoot\volya\__init__.py") { $PSScriptRoot } else { "C:\Users\term-17\projects\harness" }
$env:PYTHONPATH = $repo
python -m volya @args
