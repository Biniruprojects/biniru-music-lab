@echo off
rem UTF-8 for what this file reads from other programs and files (accented letters in a path): uv,
rem PowerShell and pyvenv.cfg write UTF-8, and cmd reads it in the console's code page. 19 Dec review: a
rem user folder with an accented letter broke the install that way. This file itself is plain ASCII.
%SystemRoot%\System32\chcp.com 65001 >nul
rem Biniru Music Lab: installs the music engine (ACE-Step 1.5 for AMD graphics cards) in %LOCALAPPDATA%\BiniruMusicLab.
rem Start-BiniruMusicLab.bat calls this (choice 1). It gets uv, a small program that installs Python and Python
rem packages (23 MB, checked against its published checksum), and Python 3.12.13, both only inside that folder, and
rem then hands over to install.py, which does the rest. Nothing else on this PC changes: no PATH, no registry.
rem Exit code 0 = installed.
setlocal
set "HERE=%~dp0"
set "ENGINE=%MUSICLAB_ENGINE_DIR%"
if not defined ENGINE set "ENGINE=%LOCALAPPDATA%\BiniruMusicLab"
set "LOGFILE=%~dp0..\logs\install.log"
if not exist "%~dp0..\logs\" mkdir "%~dp0..\logs"

rem Not UV_*: the line further down clears every UV_ variable of this PC (19 Dec: it cleared these too)
set "BML_UV_VERSION=0.11.4"
set "BML_UV_SHA=26d84455a40b0272b2ab4785cad298ff2c89cd0765b482e9f85b5a1bd880a863"
set "PY_VERSION=3.12.13"

rem --- quick checks, before anything is downloaded (install.py does the full check before the big downloads)
set "BUILD=0"
for /f "tokens=3" %%b in ('%SystemRoot%\System32\reg.exe query "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion" /v CurrentBuild 2^>nul ^| %SystemRoot%\System32\findstr.exe CurrentBuild') do set "BUILD=%%b"
if %BUILD% LSS 22000 goto win10
set "AMD="
set "NVIDIA="
%SystemRoot%\System32\reg.exe query "HKLM\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}" /s /v DriverDesc 2>nul | %SystemRoot%\System32\findstr.exe /i "Radeon AMD" >nul && set "AMD=1"
%SystemRoot%\System32\reg.exe query "HKLM\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}" /s /v DriverDesc 2>nul | %SystemRoot%\System32\findstr.exe /i "NVIDIA" >nul && set "NVIDIA=1"
if not defined AMD if defined NVIDIA goto nvidia
if not defined AMD goto nocard
if not exist "%SystemRoot%\System32\curl.exe" goto nocurl
if not exist "%SystemRoot%\System32\tar.exe" goto nocurl

rem --- only this installer's own settings for uv: none of this PC (demand 4)
for /f "delims==" %%v in ('set UV_ 2^>nul') do set "%%v="
set "PYTHONPATH="
set "PYTHONHOME="
set "VIRTUAL_ENV="
set "CONDA_PREFIX="
set "UV_PYTHON_INSTALL_DIR=%ENGINE%\python"
set "UV_CACHE_DIR=%ENGINE%\cache"
set "UV_NO_CONFIG=1"
set "UV_PYTHON_PREFERENCE=only-managed"

rem --- the engine folder: ours (biniru-engine.txt, written first), or new. Never one that holds something else:
rem install\Uninstall.bat removes a folder with that file in it.
set "FOREIGN="
if not exist "%ENGINE%\biniru-engine.txt" for /f "delims=" %%x in ('dir /b /a "%ENGINE%" 2^>nul') do set "FOREIGN=1"
if defined FOREIGN goto notours
if not exist "%ENGINE%\" mkdir "%ENGINE%"
if not exist "%ENGINE%\biniru-engine.txt" > "%ENGINE%\biniru-engine.txt" (
    echo This folder is the music engine of Biniru Music Lab: ACE-Step 1.5, its Python environment and ffmpeg.
    echo To remove it: quit Biniru Music Lab, then double-click install\Uninstall.bat in the Biniru Music Lab
    echo folder, or delete this folder.
)
if not exist "%ENGINE%\downloads\" mkdir "%ENGINE%\downloads"
if not exist "%ENGINE%\downloads\" goto nofolder
echo %date% %time% Install.bat: Windows build %BUILD%, uv %BML_UV_VERSION%, Python %PY_VERSION%>> "%LOGFILE%"

rem --- uv (curl continues a download that stopped: -C -)
if exist "%ENGINE%\uv\uv.exe" goto python
echo.
echo  Getting ready: downloading uv (23 MB) ...
pushd "%ENGINE%\downloads"
call :sha uv.zip
if /i not "%SHA%"=="%BML_UV_SHA%" "%SystemRoot%\System32\curl.exe" -L --fail --retry 5 --retry-delay 3 --retry-all-errors -C - --progress-bar -o uv.zip "https://github.com/astral-sh/uv/releases/download/%BML_UV_VERSION%/uv-x86_64-pc-windows-msvc.zip"
call :sha uv.zip
if /i not "%SHA%"=="%BML_UV_SHA%" (
    del uv.zip 2>nul
    popd
    echo Install.bat: uv download failed or damaged>> "%LOGFILE%"
    goto nouv
)
if not exist "%ENGINE%\uv\" mkdir "%ENGINE%\uv"
pushd "%ENGINE%\uv"
"%SystemRoot%\System32\tar.exe" -xf "..\downloads\uv.zip"
popd
popd
if not exist "%ENGINE%\uv\uv.exe" goto nouv

:python
echo.
echo  Getting ready: Python %PY_VERSION% (about 20 MB, only for Biniru Music Lab) ...
pushd "%ENGINE%"
"%ENGINE%\uv\uv.exe" python install %PY_VERSION% --no-bin --no-registry
rem The path is known (uv 0.11.4 names the folder like this): no "uv python find" read through for /f, which broke
rem on a & in the user folder (19 Dec review).
set "PY=%ENGINE%\python\cpython-%PY_VERSION%-windows-x86_64-none\python.exe"
popd
if not defined PY goto nopython
if not exist "%PY%" goto nopython
echo Install.bat: Python ready>> "%LOGFILE%"

"%PY%" -I -X utf8 "%HERE%install.py"
exit /b %errorlevel%

:sha
rem SHA = the sha256 of file %1 (certutil is in every Windows), or empty
set "SHA="
if not exist "%~1" exit /b 0
for /f "delims=" %%h in ('%SystemRoot%\System32\certutil.exe -hashfile "%~1" SHA256 ^| %SystemRoot%\System32\findstr.exe /v ":"') do set "SHA=%%h"
if defined SHA set "SHA=%SHA: =%"
exit /b 0

:win10
echo.
echo  Biniru Music Lab needs Windows 11. AMD's PyTorch for Windows only runs on Windows 11.
echo Install.bat: Windows build %BUILD%, stopped>> "%LOGFILE%"
exit /b 1

:nvidia
echo.
echo  This installer is for AMD Radeon graphics cards, and this PC has an NVIDIA card.
echo  For NVIDIA: download ACE-Step's own Windows package from
echo     https://files.acemusic.ai/acemusic/win/ACE-Step-1.5.7z
echo  unpack it, start Biniru Music Lab again and choose 2 to pick its folder.
echo  (We could not test that route ourselves: we have no NVIDIA card.)
echo Install.bat: NVIDIA only, stopped>> "%LOGFILE%"
exit /b 1

:nocard
echo.
echo  Biniru Music Lab needs an AMD Radeon graphics card (RX 7000 or RX 9000 series),
echo  and Windows does not report one on this PC.
echo Install.bat: no AMD card, stopped>> "%LOGFILE%"
exit /b 1

:nocurl
echo.
echo  Windows is missing curl.exe or tar.exe (they come with Windows 11). Run Windows Update, then try again.
exit /b 1

:nofolder
echo.
echo  Could not make the engine folder in %%LOCALAPPDATA%%\BiniruMusicLab. Is the disk full?
exit /b 1

:notours
echo.
echo  The folder %%LOCALAPPDATA%%\BiniruMusicLab already exists and is not from Biniru Music Lab.
echo  Rename or move that folder, then start again.
exit /b 1

:nouv
echo.
echo  Could not download uv. Check your internet connection and start again.
exit /b 1

:nopython
echo.
echo  Could not install Python %PY_VERSION%. Check your internet connection and start again.
echo  The log is in the logs folder of Biniru Music Lab: install.log
echo Install.bat: Python install failed>> "%LOGFILE%"
exit /b 1
