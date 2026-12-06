[CmdletBinding(DefaultParameterSetName='Procesar')]
param(
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$DemoRaiz,
    [string]$Codigo = $PSScriptRoot,
    [Parameter(ParameterSetName='Instalar')][switch]$Instalar,
    [Parameter(ParameterSetName='PrepararDemo')][switch]$PrepararDemo,
    [Parameter(ParameterSetName='Simular')][switch]$Simular
)
$ErrorActionPreference = 'Stop'
$Python = (Resolve-Path -LiteralPath $Python).Path
$Codigo = (Resolve-Path -LiteralPath $Codigo).Path
$DemoRaiz = (Resolve-Path -LiteralPath $DemoRaiz).Path
$raiz = Join-Path $DemoRaiz 'estados\8003'
$indice = Get-Content -Raw -LiteralPath (Join-Path $raiz 'estado.json') | ConvertFrom-Json
if ($indice.activo -notmatch '^sesion-[0-9-]+$') { throw 'Estado de demo 8003 inválido.' }
$estado = Join-Path $raiz $indice.activo
if (!(Test-Path -LiteralPath (Join-Path $estado 'datos\evaluacion.sqlite3') -PathType Leaf)) { throw 'Falta la base de 8003.' }
if ($Instalar) {
    $nombre = 'Ayllu Basket - Inactividad 8003'
    $argumentos = '-NoProfile -NonInteractive -WindowStyle Hidden -File "{0}" -Python "{1}" -DemoRaiz "{2}" -Codigo "{3}"' -f $PSCommandPath,$Python,$DemoRaiz,$Codigo
    $accion = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $argumentos -WorkingDirectory $Codigo
    $gatillo = New-ScheduledTaskTrigger -Once -At ((Get-Date).AddMinutes(1)) -RepetitionInterval (New-TimeSpan -Minutes 5)
    $ajustes = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $nombre -Action $accion -Trigger $gatillo -Settings $ajustes -Principal $principal -Force
    return
}
$env:DJANGO_SETTINGS_MODULE = 'settings_demo'
$env:AYLLU_DEMO_PUERTO = '8003'
$env:AYLLU_DEMO_ESTADO = $estado
$env:PYTHONPATH = (Join-Path $DemoRaiz 'config') + ';' + $Codigo
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
if ($PrepararDemo -or $Simular) {
    $opciones = if ($PrepararDemo) { @('preparar_demo_inactividad') } else { @('procesar_periodos_inactividad', '--simular') }
    & $Python -B (Join-Path $Codigo 'manage.py') @opciones
    exit $LASTEXITCODE
}
$archivo = Join-Path $raiz ('inactividad-' + (Get-Date -Format 'yyyy-MM') + '.log')
try {
    $salida = & $Python -B (Join-Path $Codigo 'manage.py') procesar_periodos_inactividad 2>&1
    if ($LASTEXITCODE -ne 0) { throw ($salida -join ' ') }
    Add-Content -Encoding UTF8 -LiteralPath $archivo -Value ("{0:o} OK {1}" -f (Get-Date), ($salida -join ' '))
} catch {
    Add-Content -Encoding UTF8 -LiteralPath $archivo -Value ("{0:o} ERROR {1}" -f (Get-Date), $_)
    exit 1
}
