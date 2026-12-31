# Stop Watchdog from starting at sign-in.
$startup = [Environment]::GetFolderPath('Startup')
foreach ($name in @('Watchdog Listener', 'Watchdog Window')) {
    $path = Join-Path $startup "$name.lnk"
    if (Test-Path $path) { Remove-Item $path; Write-Output "Removed: $path" } else { Write-Output "Not installed: $name" }
}
