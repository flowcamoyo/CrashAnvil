@echo off
setlocal
cd /d "%~dp0"

set "PYTHON=python"
if exist ".venv\Scripts\python.exe" set "PYTHON=.venv\Scripts\python.exe"

tasklist /fi "imagename eq CrashAnvil.exe" /fo csv /nh | find /i "CrashAnvil.exe" >nul
if not errorlevel 1 (
    echo Close CrashAnvil before rebuilding.
    exit /b 1
)
if /i "%~1"=="--recover-only" goto recover_only

call :recover_interrupted_publish
if errorlevel 1 exit /b 1
if exist "_internal.new" rmdir /s /q "_internal.new"
if exist "_internal.new" exit /b 1
if exist "CrashAnvil.exe.new" del /q "CrashAnvil.exe.new"
if exist "CrashAnvil.exe.new" exit /b 1

"%PYTHON%" -m PyInstaller --noconfirm --clean --onedir --windowed --noconsole --icon="%~dp0assets\icon.ico" --name=CrashAnvil --distpath build\release --workpath build\pyinstaller --specpath build\spec --add-data "%~dp0src\ui;src\ui" --add-data "%~dp0assets;assets" --hidden-import=webview.platforms.winforms --hidden-import=webview.platforms.edgechromium --collect-all=webview --collect-all=pythonnet --collect-all=clr_loader --collect-all=playwright main.py
if errorlevel 1 exit /b %errorlevel%
if not exist "build\release\CrashAnvil\CrashAnvil.exe" exit /b 1
if not exist "build\release\CrashAnvil\_internal" exit /b 1

robocopy "%~dp0build\release\CrashAnvil\_internal" "_internal.new" /MIR /NFL /NDL /NJH /NJS
if errorlevel 8 goto publish_failed
copy /Y "build\release\CrashAnvil\CrashAnvil.exe" "CrashAnvil.exe.new" >nul
if errorlevel 1 goto publish_failed
if not exist "CrashAnvil.exe.new" goto publish_failed

set "HAD_OLD_INTERNAL=0"
set "HAD_OLD_EXE=0"
if exist "_internal" set "HAD_OLD_INTERNAL=1"
if exist "CrashAnvil.exe" set "HAD_OLD_EXE=1"
if "%HAD_OLD_INTERNAL%"=="1" (
    robocopy "_internal" "_internal.previous" /MIR /NFL /NDL /NJH /NJS
    if errorlevel 8 goto publish_failed
)
if "%HAD_OLD_EXE%"=="1" (
    copy /Y "CrashAnvil.exe" "CrashAnvil.exe.previous" >nul
    if errorlevel 1 goto publish_failed
)

echo %HAD_OLD_INTERNAL% %HAD_OLD_EXE%>"CrashAnvil.publish.new"
if not exist "CrashAnvil.publish.new" goto publish_failed
ren "CrashAnvil.publish.new" "CrashAnvil.publish"
if errorlevel 1 goto publish_failed

if exist "_internal" (
    rmdir /s /q "_internal"
    if exist "_internal" goto publish_failed
)
ren "_internal.new" "_internal"
if errorlevel 1 goto publish_failed
if exist "CrashAnvil.exe" (
    del /q "CrashAnvil.exe"
    if exist "CrashAnvil.exe" goto publish_failed
)
ren "CrashAnvil.exe.new" "CrashAnvil.exe"
if errorlevel 1 goto publish_failed
if not exist "CrashAnvil.exe" goto publish_failed

del /q "CrashAnvil.publish"
if exist "CrashAnvil.publish" goto publish_failed
call :recover_interrupted_publish
if errorlevel 1 exit /b 1
endlocal
exit /b 0

:recover_only
call :recover_interrupted_publish
if errorlevel 1 exit /b 1
endlocal
exit /b 0

:publish_failed
echo Could not stage the new CrashAnvil bundle; recovering the previous bundle.
call :recover_interrupted_publish
if errorlevel 1 exit /b 1
if exist "CrashAnvil.publish" exit /b 1
if exist "_internal.new" rmdir /s /q "_internal.new"
if exist "CrashAnvil.exe.new" del /q "CrashAnvil.exe.new"
exit /b 1

:recover_interrupted_publish
if not exist "CrashAnvil.publish" goto cleanup_marker_temp
for %%I in (CrashAnvil.publish) do if not "%%~zI"=="5" goto recovery_failed
set "HAD_OLD_INTERNAL="
set "HAD_OLD_EXE="
set "MARKER_EXTRA="
for /f "tokens=1,2,3" %%A in (CrashAnvil.publish) do (set "HAD_OLD_INTERNAL=%%A"&set "HAD_OLD_EXE=%%B"&set "MARKER_EXTRA=%%C")
if not "%HAD_OLD_INTERNAL%"=="0" if not "%HAD_OLD_INTERNAL%"=="1" goto recovery_failed
if not "%HAD_OLD_EXE%"=="0" if not "%HAD_OLD_EXE%"=="1" goto recovery_failed
if defined MARKER_EXTRA goto recovery_failed
(echo %HAD_OLD_INTERNAL% %HAD_OLD_EXE%)>"CrashAnvil.publish.verify"
if not exist "CrashAnvil.publish.verify" goto recovery_failed
fc /b "CrashAnvil.publish" "CrashAnvil.publish.verify" >nul
if errorlevel 1 goto invalid_publish_marker
del /q "CrashAnvil.publish.verify"
if exist "CrashAnvil.publish.verify" goto recovery_failed
if "%HAD_OLD_INTERNAL%"=="1" if not exist "_internal.previous\" goto recovery_failed
if "%HAD_OLD_EXE%"=="1" if not exist "CrashAnvil.exe.previous" goto recovery_failed
if "%HAD_OLD_EXE%"=="1" if exist "CrashAnvil.exe.previous\" goto recovery_failed

if "%HAD_OLD_INTERNAL%"=="1" goto restore_previous_internal
if not exist "_internal" goto restore_previous_exe
rmdir /s /q "_internal"
if exist "_internal" goto recovery_failed
goto restore_previous_exe

:restore_previous_internal
if exist "_internal" rmdir /s /q "_internal"
if exist "_internal" goto recovery_failed
robocopy "_internal.previous" "_internal" /MIR /NFL /NDL /NJH /NJS
if errorlevel 8 goto recovery_failed

:restore_previous_exe
if "%HAD_OLD_EXE%"=="1" goto copy_previous_exe
if not exist "CrashAnvil.exe" goto finish_recovery
del /q "CrashAnvil.exe"
if exist "CrashAnvil.exe" goto recovery_failed
goto finish_recovery

:copy_previous_exe
copy /Y "CrashAnvil.exe.previous" "CrashAnvil.exe" >nul
if errorlevel 1 goto recovery_failed
if not exist "CrashAnvil.exe" goto recovery_failed

goto finish_recovery

:finish_recovery
del /q "CrashAnvil.publish"
if exist "CrashAnvil.publish" goto recovery_failed
goto cleanup_previous

:invalid_publish_marker
del /q "CrashAnvil.publish.verify"
if exist "CrashAnvil.publish.verify" goto recovery_failed
goto recovery_failed

:cleanup_marker_temp
if exist "CrashAnvil.publish.new" del /q "CrashAnvil.publish.new"
if exist "CrashAnvil.publish.verify" del /q "CrashAnvil.publish.verify"
if exist "CrashAnvil.publish.verify" goto recovery_failed
if exist "CrashAnvil.publish.new" goto recovery_failed
goto cleanup_previous

:cleanup_previous
if exist "_internal.previous" rmdir /s /q "_internal.previous"
if exist "_internal.previous" goto recovery_failed
if exist "CrashAnvil.exe.previous" del /q "CrashAnvil.exe.previous"
if exist "CrashAnvil.exe.previous" goto recovery_failed
exit /b 0

:recovery_failed
echo Could not safely restore the previous CrashAnvil bundle. Backup files were retained where possible.
exit /b 1
