Dim shell, scriptPath
Set shell = CreateObject("WScript.Shell")
scriptPath = Left(WScript.ScriptFullName, InStrRev(WScript.ScriptFullName, "\"))
shell.CurrentDirectory = scriptPath
shell.Run "powershell -ExecutionPolicy Bypass -File """ & scriptPath & "GPU Swap - Close.ps1""", 0, False
