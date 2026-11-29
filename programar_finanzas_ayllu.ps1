$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonCandidates = @(
    (Join-Path $ProjectRoot ".venv\Scripts\python.exe"),
    (Join-Path $ProjectRoot "venv\Scripts\python.exe")
)
$Python = $PythonCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
$Manage = Join-Path $ProjectRoot "manage.py"

if (-not $Python) {
    throw "No se encontró Python en .venv\Scripts\python.exe ni venv\Scripts\python.exe."
}
if (-not (Test-Path $Manage)) {
    throw "No se encontró manage.py. Ejecuta este script desde la carpeta raíz del proyecto."
}

Write-Host "Se crearán dos tareas de Windows para Ayllu Basket:" -ForegroundColor Cyan
Write-Host "1. Preparar las cuotas del mes siguiente: día 23 de cada mes, 08:00."
Write-Host "2. Recordatorios de cobranza y reintentos de correo: todos los días, 08:15."
Write-Host "El equipo debe estar encendido y la sesión de Windows iniciada."
Write-Host "Configuración confirmada: $15.000 por jugador y vencimiento el día 1 del mes correspondiente."
Write-Host "La cuota se prepara anticipadamente para que el aviso previo pueda enviarse antes del vencimiento." -ForegroundColor Yellow

$confirmar = Read-Host "¿Confirmas la programación de estas tareas? Escribe SI"
if ($confirmar -ne "SI") {
    Write-Host "No se creó ninguna tarea."
    exit 0
}

$MonthlyAction = New-ScheduledTaskAction `
    -Execute $Python `
    -Argument ('"{0}" generar_cuotas_mensuales --proximo-mes' -f $Manage) `
    -WorkingDirectory $ProjectRoot
$DailyAction = New-ScheduledTaskAction `
    -Execute $Python `
    -Argument ('"{0}" procesar_recordatorios_cuotas' -f $Manage) `
    -WorkingDirectory $ProjectRoot

$MonthlyTrigger = New-ScheduledTaskTrigger -Monthly -DaysOfMonth 23 -At 8:00am
$DailyTrigger = New-ScheduledTaskTrigger -Daily -At 8:15am
$Settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
$Principal = New-ScheduledTaskPrincipal `
    -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive `
    -RunLevel Limited

Register-ScheduledTask `
    -TaskName "Ayllu Basket - Generar cuotas mensuales" `
    -Action $MonthlyAction `
    -Trigger $MonthlyTrigger `
    -Settings $Settings `
    -Principal $Principal `
    -Description "Genera las cuotas mensuales de Ayllu Basket y envía las notificaciones iniciales." `
    -Force | Out-Null

Register-ScheduledTask `
    -TaskName "Ayllu Basket - Recordatorios de cobranza" `
    -Action $DailyAction `
    -Trigger $DailyTrigger `
    -Settings $Settings `
    -Principal $Principal `
    -Description "Envía recordatorios de cuotas, alertas de morosidad y reintenta correos pendientes." `
    -Force | Out-Null

Write-Host "Tareas programadas correctamente." -ForegroundColor Green
Write-Host "Puedes revisarlas en el Programador de tareas de Windows."
Write-Host "Para eliminarlas: Unregister-ScheduledTask -TaskName 'Ayllu Basket - Generar cuotas mensuales' -Confirm:`$false"
Write-Host "y Unregister-ScheduledTask -TaskName 'Ayllu Basket - Recordatorios de cobranza' -Confirm:`$false"
