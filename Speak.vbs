' Launch Speak silently with zero terminal window.
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
venvPyw = dir & "\.venv\Scripts\pythonw.exe"
If fso.FileExists(venvPyw) Then
    pyw = """" & venvPyw & """"
Else
    pyw = "pythonw.exe"
End If
cmd = pyw & " -X utf8 """ & dir & "\speak.pyw"""
shell.CurrentDirectory = dir
shell.Run cmd, 0, False
