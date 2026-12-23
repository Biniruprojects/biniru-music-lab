@echo off
rem UTF-8 for what this file reads from other programs and files (accented letters in a path): uv,
rem PowerShell and pyvenv.cfg write UTF-8, and cmd reads it in the console's code page. 19 Dec review: a
rem user folder with an accented letter broke the install that way. This file itself is plain ASCII.
%SystemRoot%\System32\chcp.com 65001 >nul
rem Biniru Music Lab: removes the music engine that install.py put in %LOCALAPPDATA%\BiniruMusicLab (ACE-Step 1.5,
rem its Python environment, Python, uv, ffmpeg). Your songs, models, sounds and settings are in the Biniru Music Lab
rem folder itself: they stay. Only a folder with biniru-engine.txt in it is removed: never a folder of something else.
setlocal
set "ENGINE=%MUSICLAB_ENGINE_DIR%"
if not defined ENGINE set "ENGINE=%LOCALAPPDATA%\BiniruMusicLab"
title Biniru Music Lab - remove the music engine
if not exist "%ENGINE%\biniru-engine.txt" goto nothing

echo.
echo  This removes the music engine of Biniru Music Lab (about 12 GB; with YuE2 and Flash up to 43 GB):
echo  ACE-Step 1.5, YuE2 and ACE Music Flash if you installed them, their Python and ffmpeg,
echo  from your AppData\Local\BiniruMusicLab folder.
echo.
echo  Your songs, models, sounds and settings stay: they are in the Biniru Music Lab folder.
echo  Quit Biniru Music Lab first: right-click its icon by the clock, click Quit.
echo.
%SystemRoot%\System32\choice.exe /c YN /n /m "  Remove the music engine? Press Y for yes, N for no: "
if errorlevel 2 exit /b 0

rem Renamed first (19 Dec review): Windows does not rename a folder with a file in use, so nothing is removed
rem while Biniru Music Lab still runs. rd alone went on past such files, removed the marker, and then nothing
rem could remove (or install into) what was left.
for %%d in ("%ENGINE%") do set "LEAF=%%~nxd"
if exist "%ENGINE%.removing\" rd /s /q "%ENGINE%.removing" 2>nul
ren "%ENGINE%" "%LEAF%.removing" 2>nul
if exist "%ENGINE%\" goto busy
rd /s /q "%ENGINE%.removing" 2>nul
rem v1.2: ACE Music Flash keeps its graphics-card caches here when the engine folder has letters like e-umlaut
rem in it (app\flash.py, ascii_dir). Only caches, made again when needed.
if exist "%ProgramData%\BiniruMusicLab\" rd /s /q "%ProgramData%\BiniruMusicLab" 2>nul
echo.
echo  Removed. To remove Biniru Music Lab completely, delete its folder too
echo  (first copy the folder library somewhere if you want to keep your songs).
echo.
pause
exit /b 0

:busy
echo.
echo  Some files are still in use. Quit Biniru Music Lab (icon by the clock, Quit),
echo  then double-click this file again.
echo.
pause
exit /b 1

:nothing
echo.
echo  There is no music engine of Biniru Music Lab on this PC: nothing to remove.
echo.
pause
exit /b 0
