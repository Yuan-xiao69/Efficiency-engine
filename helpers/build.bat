@echo off
set CSC=C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe
set OUT=%~dp0hermes_location.exe
set SRC=%~dp0location_helper\Program.cs
set WINMD=C:\Windows\System32\WinMetadata

%CSC% /nologo /target:exe /out:"%OUT%" ^
  /r:System.Windows.Forms.dll ^
  /r:System.Runtime.WindowsRuntime.dll ^
  /r:System.Runtime.dll ^
  /r:"%WINMD%\Windows.Devices.winmd" ^
  /r:"%WINMD%\Windows.Foundation.winmd" ^
  "%SRC%"
