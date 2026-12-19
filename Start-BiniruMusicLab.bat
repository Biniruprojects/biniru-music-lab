@echo off
rem UTF-8 for what this file reads from other programs and files (accented letters in a path): uv,
rem PowerShell and pyvenv.cfg write UTF-8, and cmd reads it in the console's code page. 19 Dec review: a
rem user folder with an accented letter broke the install that way. This file itself is plain ASCII.
%SystemRoot%\System32\chcp.com 65001 >nul
setlocal
title Biniru Music Lab
cd /d "%~dp0"

rem Starts Biniru Music Lab without a black window: an icon appears by the clock and the page opens by itself.
rem Right-click the icon for Restart, Show the log and Quit.
rem It uses the Python of your ACE-Step 1.5 install. Where that is: MUSICLAB_ACE_ROOT, else "ace_root" in
rem settings.json (Models ^& settings ^> Paths writes it), else the folder ACE-Step-1.5 next to this file, else the
rem engine that the installer put in %LOCALAPPDATA%\BiniruMusicLab (only once installed.txt says it is complete).
rem A path in settings.json is only used when it starts with a drive letter and has no character that breaks
rem a .bat line (the list is in app\settings.py, BAD_CHARS). No ACE-Step anywhere: a menu offers to install it.

set "ACE=%MUSICLAB_ACE_ROOT%"
if not defined ACE if exist "settings.json" (
    for /f "usebackq delims=" %%a in (`%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe -NoProfile -Command "try { $p = (Get-Content -Raw -Encoding UTF8 'settings.json' | ConvertFrom-Json).ace_root; if ($p -match '^[A-Za-z]:\\' -and $p -notmatch '[&|<>^%%!]' -and -not $p.Contains([char]34)) { $p } } catch {}"`) do set "ACE=%%a"
)
set "ENGINE=%MUSICLAB_ENGINE_DIR%"
if not defined ENGINE set "ENGINE=%LOCALAPPDATA%\BiniruMusicLab"
rem ACE-Step next to this file only counts with a Python in it (like app\settings.py, has_ace_python)
set "BESIDE="
for %%v in ("venv_rocm\Scripts\pythonw.exe" ".venv\Scripts\pythonw.exe" "python_embedded\pythonw.exe") do if exist "%~dp0ACE-Step-1.5\%%~v" set "BESIDE=1"
if not defined ACE if not defined BESIDE if exist "%ENGINE%\installed.txt" set "ACE=%ENGINE%\ace"
if not defined ACE set "ACE=%~dp0ACE-Step-1.5"

:find
set "PYW="
for %%v in ("%ACE%\venv_rocm" "%ACE%\.venv") do (
    if not defined PYW if exist "%%~v\Scripts\pythonw.exe" call :venv "%%~v"
)
if not defined PYW if exist "%ACE%\python_embedded\pythonw.exe" set "PYW=%ACE%\python_embedded\pythonw.exe"
if not defined PYW if not defined PICKED_ONCE goto menu
if not defined PYW goto nopython

start "" "%PYW%" -m app.launcher
exit /b 0

:venv
rem The pythonw.exe inside a venv can be a console program (uv makes it one): that opened a black window
rem (18 Dec). So start the real pythonw.exe of the Python the venv was made from ("home" in pyvenv.cfg), and
rem tell it which venv to use with __PYVENV_LAUNCHER__: the same thing the venv's own launcher does.
set "BASE="
if exist "%~1\pyvenv.cfg" for /f "usebackq tokens=1,* delims== " %%a in ("%~1\pyvenv.cfg") do if /i "%%a"=="home" set "BASE=%%b"
if defined BASE if exist "%BASE%\pythonw.exe" (
    set "__PYVENV_LAUNCHER__=%~1\Scripts\pythonw.exe"
    set "PYW=%BASE%\pythonw.exe"
    exit /b 0
)
set "PYW=%~1\Scripts\pythonw.exe"
exit /b 0

:menu
rem No ACE-Step found (19 Dec, a first test as a new user got stuck here on GitHub): install it, in one key press.
rem install\Install.bat checks the PC, gets everything, tests the graphics card and returns 0 when it is ready.
if defined MENU_ONCE goto nopython
set "MENU_ONCE=1"
set "ONE=Install it for me: about 4 GB to download, 10 to 30 minutes, only once."
if exist "%ENGINE%\state.json" set "ONE=Go on installing it: it stopped before it was done."
echo.
echo  Biniru Music Lab needs its music engine, ACE-Step 1.5, and it is not on this PC yet.
echo.
echo    1  %ONE%
echo       It needs an AMD Radeon graphics card. Nothing else on your PC changes.
echo    2  I have ACE-Step 1.5 already: let me choose its folder.
echo    3  Close.
echo.
%SystemRoot%\System32\choice.exe /c 123 /n /m "  Press 1, 2 or 3: "
if errorlevel 3 exit /b 1
if errorlevel 2 goto pick
title Biniru Music Lab - installing
call "%~dp0install\Install.bat"
if errorlevel 1 goto stopped
title Biniru Music Lab
set "ACE=%ENGINE%\ace"
goto find

:stopped
echo.
pause
exit /b 1

:pick
rem ACE-Step is not where it was looked for: ask for its folder once, in a folder window (before 19 Dec: settings.json
rem by hand, every \ written twice). The launcher checks the folder and keeps it in settings.json (MUSICLAB_PICKED_ACE).
set "PICKED_ONCE=1"
echo.
echo  A window opens now: choose your ACE-Step-1.5 folder.
set "PICKED="
for /f "usebackq delims=" %%a in (`%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe -NoProfile -STA -Command "Add-Type -AssemblyName System.Windows.Forms; $d = New-Object System.Windows.Forms.FolderBrowserDialog; $d.Description = 'Biniru Music Lab: choose your ACE-Step-1.5 folder'; $d.ShowNewFolderButton = $false; $o = New-Object System.Windows.Forms.Form; $o.TopMost = $true; if ($d.ShowDialog($o) -eq 'OK') { $d.SelectedPath }"`) do set "PICKED=%%a"
if not defined PICKED goto nopython
if not exist "%PICKED%\acestep\" goto nopython
set "ACE=%PICKED%"
set "MUSICLAB_PICKED_ACE=%PICKED%"
goto find

:nopython
echo.
echo  Biniru Music Lab could not find ACE-Step 1.5.
rem The folder is shown with !ACE! (delayed): a folder name with & in it is then only text, never a command.
setlocal EnableDelayedExpansion
echo  It looked in:  !ACE!
echo  for one of:    venv_rocm\Scripts  .venv\Scripts  python_embedded
echo.
echo  Start this file again: choose 1 to install it, or 2 to choose its folder.
echo.
pause
exit /b 1
