' Optional silent launcher (no console window) for Windows Startup folder
Set objShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
objShell.CurrentDirectory = scriptDir
objShell.Run """" & scriptDir & "\.venv\Scripts\pythonw.exe"" -m atlas.app", 0, False
