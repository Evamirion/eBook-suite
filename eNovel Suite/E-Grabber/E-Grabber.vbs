' E-Grabber launcher - starts the app WITHOUT a console (CLI) window.
' Double-click this file to run E-Grabber.
Option Explicit
Dim sh, fso, appDir, pyw
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
appDir = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = appDir
pyw = appDir & "\venv\Scripts\pythonw.exe"

If fso.FileExists(pyw) Then
    ' Normal start: no console window
    sh.Run """" & pyw & """ """ & appDir & "\main.py""", 0, False
Else
    ' First run: show run.bat so the user can see the installation progress
    sh.Run """" & appDir & "\run.bat""", 1, False
End If
