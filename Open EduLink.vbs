' Double-click to open the built desktop app with this project's real data.
Option Explicit
Dim fs, shell, root, app
Set fs = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")
root = fs.GetParentFolderName(WScript.ScriptFullName)
app = fs.BuildPath(root, "dist\EduLink\EduLink.exe")
If Not fs.FileExists(app) Then
    MsgBox "The desktop app has not been built yet. See DESKTOP.md.", 48, "EduLink"
Else
    shell.Run Chr(34) & app & Chr(34) & " --workspace " & Chr(34) & root & Chr(34), 1, False
End If
