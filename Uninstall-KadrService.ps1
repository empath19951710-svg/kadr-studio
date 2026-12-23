param([string]$TaskName = 'Kadr Video Studio')

$ErrorActionPreference = 'Stop'
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Output "Задача «$TaskName» удалена. Уже запущенный «Кадр» работает до перезагрузки или ручной остановки."
} else {
    Write-Output "Задача «$TaskName» не найдена."
}
