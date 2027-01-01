@echo off
setlocal
cd /d "%~dp0"

echo Creating Desktop shortcut for Argon Voice...
powershell -NoProfile -Command "$ws = New-Object -ComObject WScript.Shell; $desk = [Environment]::GetFolderPath('Desktop'); $sc = $ws.CreateShortcut((Join-Path $desk 'Argon Voice.lnk')); $sc.TargetPath = '%~dp0run_atlas_silent.vbs'; $sc.WorkingDirectory = '%~dp0'; $sc.Description = 'Launch Argon Voice & Top Quick-Access Widget'; $sc.Save(); Write-Host 'Created shortcut on Desktop: Argon Voice.lnk'"

echo.
set /p ADD_STARTUP="Also auto-start Argon when Windows boots? (y/N): "
if /i "%ADD_STARTUP%"=="y" (
    powershell -NoProfile -Command "$ws = New-Object -ComObject WScript.Shell; $st = [Environment]::GetFolderPath('Startup'); $sc = $ws.CreateShortcut((Join-Path $st 'Argon Voice.lnk')); $sc.TargetPath = '%~dp0run_atlas_silent.vbs'; $sc.WorkingDirectory = '%~dp0'; $sc.Description = 'Auto-start Argon Voice'; $sc.Save(); Write-Host 'Added to Windows Startup folder!'"
)

echo.
echo Done! You can double-click "Argon Voice" on your Desktop anytime.
pause
