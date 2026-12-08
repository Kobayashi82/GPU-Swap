Dim shell, scriptPath, args
Set shell = CreateObject("WScript.Shell")
scriptPath = Left(WScript.ScriptFullName, InStrRev(WScript.ScriptFullName, "\"))
args = ""
If WScript.Arguments.Count > 0 Then args = " -Minutos " & WScript.Arguments(0)
shell.Run "powershell -ExecutionPolicy Bypass -File """ & scriptPath & "GPU Swap - Pausa.ps1""" & args, 0, True
