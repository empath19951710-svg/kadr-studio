# Регистрирует «Кадр» в планировщике Windows: запуск при входе в систему и проверка
# сторожа каждые 5 минут. Права администратора не нужны: задача работает от имени
# текущего пользователя, поэтому ключи Google (DPAPI) остаются доступны.
param(
    [ValidateRange(1, 65535)]
    [int]$Port = 8765,
    [string]$TaskName = 'Kadr Video Studio',
    [string]$Python
)

$ErrorActionPreference = 'Stop'

if (-not $Python) {
    $Python = @(
        (Get-Command pythonw.exe -CommandType Application -ErrorAction SilentlyContinue |
            Where-Object { $_.Source -notlike '*\Microsoft\WindowsApps\*' } |
            Select-Object -First 1 -ExpandProperty Source)
    ) | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } | Select-Object -First 1
}
if (-not $Python) {
    throw 'Не найден pythonw.exe (Python 3.11+). Укажите путь параметром -Python.'
}

$service = Join-Path $PSScriptRoot 'kadr_service.py'
$user = "$env:USERDOMAIN\$env:USERNAME"
$action = New-ScheduledTaskAction -Execute $Python -Argument "`"$service`" --port $Port" -WorkingDirectory $PSScriptRoot
$logon = New-ScheduledTaskTrigger -AtLogOn -User $user
$watch = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -DontStopOnIdleEnd
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $logon, $watch -Settings $settings `
    -Principal $principal -Description 'Kadr Video Studio local desktop service (kadr_service.py)' -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName

$python = $Python -replace 'pythonw\.exe$', 'python.exe'
for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Seconds 1
    & $python $service --port $Port --status *> $null
    if ($LASTEXITCODE -eq 0) {
        Write-Output "«Кадр» работает: http://127.0.0.1:$Port (задача «$TaskName»)"
        exit 0
    }
}
Write-Warning "Задача «$TaskName» зарегистрирована, но «Кадр» ещё не ответил. См. data/service.log"
exit 1
