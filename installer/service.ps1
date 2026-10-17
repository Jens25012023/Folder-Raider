param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('Check', 'Install', 'Uninstall')]
    [string] $Action,
    [Parameter(Mandatory = $true)]
    [string] $InstallDir
)

$ErrorActionPreference = 'Stop'
$serviceName = 'FolderRaider'
$exe = Join-Path $InstallDir 'Service\FolderRaiderService.exe'
$quotedExe = '"' + $exe + '"'

try {
    $service = Get-Service -ErrorAction Stop | Where-Object { $_.Name -eq $serviceName }
    if ($service) {
        $registration = Get-CimInstance Win32_Service -Filter "Name='$serviceName'"
        if ($registration.PathName -ne $quotedExe) {
            throw "Ein anderer Folder-Raider-Dienst ist bereits registriert. Diesen zuerst deinstallieren."
        }
    }

    switch ($Action) {
        'Check' {
            $desktop = Join-Path $InstallDir 'FolderRaider.exe'
            $running = Get-Process -ErrorAction Stop | Where-Object {
                $_.Path -eq $desktop -or $_.Path -eq $exe
            }
            if ($running -or ($service -and $service.Status -ne 'Stopped')) {
                throw "Folder Raider zuerst ueber das Tray-Menue beenden und den Dienst in services.msc stoppen."
            }
        }
        'Install' {
            if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) {
                throw "Die Dienstdatei fehlt: $exe"
            }
            if (-not $service) {
                New-Service -Name $serviceName -BinaryPathName $quotedExe -DisplayName 'Folder Raider' `
                    -Description 'Verschiebt Dateien aus Quellordnern in einen zentralen Zielordner.' `
                    -StartupType Manual | Out-Null
            }
            # Vorhandenes Dienstkonto und Starttyp bei Updates unveraendert lassen.
        }
        'Uninstall' {
            if ($service) {
                if ($service.Status -ne 'Stopped') {
                    Stop-Service -Name $serviceName -ErrorAction Stop
                    $service.WaitForStatus('Stopped', [TimeSpan]::FromSeconds(60))
                }
                & "$env:SystemRoot\System32\sc.exe" delete $serviceName
                if ($LASTEXITCODE -ne 0) {
                    throw "Dienst konnte nicht entfernt werden (sc.exe: $LASTEXITCODE)."
                }
            }
        }
    }
    exit 0
}
catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
