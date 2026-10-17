$ErrorActionPreference = 'Stop'
$setup = Join-Path $PSScriptRoot '..\dist\Setup.exe'
$installDir = Join-Path $env:ProgramFiles 'Folder Raider'
$dataDir = Join-Path $env:ProgramData 'Folder Raider'
$config = Join-Path $dataDir 'settings.json'
if (Get-Service -Name FolderRaider -ErrorAction SilentlyContinue) {
    throw 'Dieser Test darf nur auf einem frischen CI-Runner ohne vorhandenen Dienst laufen.'
}
if (Test-Path -LiteralPath $dataDir) {
    throw 'Dieser Test erwartet einen frischen CI-Runner ohne Dienstkonfiguration.'
}
$process = Start-Process -FilePath $setup -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART' `
    -Wait -PassThru
if ($process.ExitCode -ne 0) {
    throw "Setup fehlgeschlagen: $($process.ExitCode)"
}
try {
    foreach ($relative in @('FolderRaider.exe', 'Service\FolderRaiderService.exe',
                             'Service\_internal\python312.dll', 'unins000.exe')) {
        if (-not (Test-Path -LiteralPath (Join-Path $installDir $relative))) {
            throw "Installierte Datei fehlt: $relative"
        }
    }
    $service = Get-CimInstance Win32_Service -Filter "Name='FolderRaider'"
    if (-not $service -or $service.StartMode -ne 'Manual' -or $service.State -ne 'Stopped') {
        throw 'Der Dienst muss registriert, manuell und gestoppt sein.'
    }
    if ($service.PathName -ne ('"' + (Join-Path $installDir 'Service\FolderRaiderService.exe') + '"')) {
        throw 'Falscher Dienstpfad.'
    }
    New-Item -Path $dataDir -ItemType Directory | Out-Null
    '{"settings":{"auto_run":false},"clients":[]}' | Set-Content -LiteralPath $config -Encoding UTF8
    # PowerShell 7 schreibt UTF-8 ohne BOM; entspricht dem Export der App.
    Start-Service -Name FolderRaider
    $controller = Get-Service -Name FolderRaider
    $controller.WaitForStatus('Running', [TimeSpan]::FromSeconds(30))
    Start-Sleep -Seconds 3
    $controller.Refresh()
    if ($controller.Status -ne 'Running') {
        throw 'Der installierte Dienst wurde unerwartet beendet.'
    }
    Stop-Service -Name FolderRaider
    $controller.WaitForStatus('Stopped', [TimeSpan]::FromSeconds(60))
    # Wiederholte Installation muss Dienstkonto und Starttyp erhalten.
    $process = Start-Process -FilePath $setup -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART' `
        -Wait -PassThru
    if ($process.ExitCode -ne 0) {
        throw "Erneute Installation fehlgeschlagen: $($process.ExitCode)"
    }
    if ((Get-Content -LiteralPath $config -Raw) -notmatch '"auto_run":false') {
        throw 'Die Konfiguration wurde bei der erneuten Installation veraendert.'
    }
}
finally {
    $controller = Get-Service -Name FolderRaider -ErrorAction SilentlyContinue
    if ($controller -and $controller.Status -ne 'Stopped') {
        Stop-Service -Name FolderRaider
        $controller.WaitForStatus('Stopped', [TimeSpan]::FromSeconds(60))
    }
    $process = Start-Process -FilePath (Join-Path $installDir 'unins000.exe') `
        -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART' -Wait -PassThru
    if ($process.ExitCode -ne 0) {
        throw "Deinstallation fehlgeschlagen: $($process.ExitCode)"
    }
}
if (Get-Service -Name FolderRaider -ErrorAction SilentlyContinue) {
    throw 'Der Dienst ist nach der Deinstallation noch registriert.'
}
if (-not (Test-Path -LiteralPath $config)) {
    throw 'Die Deinstallation darf keine Konfigurationsdateien loeschen.'
}
Write-Output 'Setup-, Wiederholungsinstallations- und Deinstallationstest erfolgreich.'
