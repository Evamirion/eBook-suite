Set fso = CreateObject("Scripting.FileSystemObject")
Set WshShell = CreateObject("WScript.Shell")
strRoot = fso.GetParentFolderName(WScript.ScriptFullName)
strPyw = strRoot & "\.venv\Scripts\pythonw.exe"
strAppDir = strRoot & "\Novel translator"
strScript = strAppDir & "\qtai_translator.pyw"

If Not fso.FileExists(strPyw) Then
    MsgBox "Chua tim thay moi truong ao .venv dung chung!" & vbCrLf & "Vui long chay file install.bat o thu muc goc truoc.", vbExclamation, "Novel Translator"
    WScript.Quit 1
End If

WshShell.CurrentDirectory = strAppDir
WshShell.Environment("PROCESS")("PYTHONUTF8") = "1"
WshShell.Environment("PROCESS")("PYTHONIOENCODING") = "utf-8"
WshShell.Run """" & strPyw & """ """ & strScript & """", 0, False
