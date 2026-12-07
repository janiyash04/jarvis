@echo off
rem Enables Wake-on-LAN settings in Windows (asks for admin).
powershell -NoProfile -Command "Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File %~dp0..\scripts\enable_wake_on_lan.ps1'"
