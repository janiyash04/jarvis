' Launches Jarvis completely silently — no console window, no PowerShell,
' nothing visible at all except the tray icon once it's running.
' Double-click this file any time to start Jarvis by hand, or put a
' shortcut to it in your Windows Startup folder so it launches
' automatically every time you log in.

Set WshShell = CreateObject("WScript.Shell")
Set FileSystem = CreateObject("Scripting.FileSystemObject")
Root = FileSystem.GetParentFolderName(WScript.ScriptFullName)
PackagedExe = Root & "\Jarvis.exe"
Pythonw = Root & "\venv\Scripts\pythonw.exe"

WshShell.CurrentDirectory = Root
If FileSystem.FileExists(PackagedExe) Then
    WshShell.Run """" & PackagedExe & """", 0, False
ElseIf FileSystem.FileExists(Pythonw) Then
    ' 2026-11-01: run under the watchdog (restarts Jarvis if it crashes).
    WshShell.Run """" & Pythonw & """ """ & Root & "\jarvis_watchdog.py" & """", 0, False
Else
    On Error Resume Next
    Err.Clear
    WshShell.Run "pyw.exe -3 """ & Root & "\main.py" & """", 0, False
    If Err.Number <> 0 Then
        Err.Clear
        WshShell.Run "pythonw.exe """ & Root & "\main.py" & """", 0, False
    End If
    If Err.Number <> 0 Then
        MsgBox "JARVIS could not find Jarvis.exe, venv\Scripts\pythonw.exe, pyw.exe, or pythonw.exe. Install the Python requirements first.", 16, "JARVIS"
    End If
    On Error GoTo 0
End If
