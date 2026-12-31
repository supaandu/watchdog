# Start Watchdog (the hidden listener and the tray window) whenever you sign in to Windows.
$app = $PSScriptRoot
$startup = [Environment]::GetFolderPath('Startup')
$pythonw = Join-Path $app '.venv\Scripts\pythonw.exe'
$shell = New-Object -ComObject WScript.Shell
foreach ($item in @(@('Watchdog Listener', 'service.py'), @('Watchdog Window', 'focus_app.py'))) {
    $path = Join-Path $startup "$($item[0]).lnk"
    $link = $shell.CreateShortcut($path)
    $link.TargetPath = $pythonw
    $link.Arguments = $item[1]
    $link.WorkingDirectory = $app
    $link.Save()
    Write-Output "Installed: $path"
}
