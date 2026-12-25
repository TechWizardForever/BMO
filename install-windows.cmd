@echo off
rem BMO Lite for Windows 10 and 11 (2026-12-23): installs BMO for the person signed in, in %LOCALAPPDATA%\BMO, with
rem no administrator. Double-click it, or run it again to finish an install that stopped or to update BMO.
rem It uses what comes with Windows (curl, tar, certutil) to fetch uv, git and OpenSSH, each checked against its
rem SHA-256; copies BMO from GitHub at his newest release signed with his release key (the key is below, so a copy
rem that isn't his is never run); makes his Python with uv; then installer\windows_setup.py does the rest.
rem For tests only: BEMO_REPO (another copy of BMO) and BEMO_ALLOWED_SIGNERS (another key file).
setlocal EnableExtensions
set "BMO_HOME=%LOCALAPPDATA%\BMO"
set "DL=%BMO_HOME%\downloads"
set "TOOLS=%BMO_HOME%\tools"
set "REPO=https://github.com/TechWizardForever/BMO.git"
if defined BEMO_REPO set "REPO=%BEMO_REPO%"
set "SIGNERS=%BMO_HOME%\allowed_signers"
set "GH=https://github.com"
echo Installing BMO...
if not exist "%DL%" mkdir "%DL%" || goto failed
if not exist "%TOOLS%" mkdir "%TOOLS%" || goto failed

call :fetch "%GH%/astral-sh/uv/releases/download/0.13.13/uv-x86_64-pc-windows-msvc.zip" uv-x86_64-pc-windows-msvc.zip b656d0fee47bfac6d2656743c74131b248aaadcfa7359fa0b0c05b07d8ed576a || goto failed
call :unpack uv-x86_64-pc-windows-msvc.zip uv || goto failed
call :fetch "%GH%/git-for-windows/git/releases/download/v2.56.1.windows.2/MinGit-2.56.1.2-64-bit.zip" MinGit-2.56.1.2-64-bit.zip e9a9cad9be796c049d2bf709aadb728d85615011675b8e0c67548bda66f30d28 || goto failed
call :unpack MinGit-2.56.1.2-64-bit.zip git || goto failed
call :fetch "%GH%/PowerShell/Win32-OpenSSH/releases/download/10.4.0.0p1-Preview/OpenSSH-Win64.zip" OpenSSH-Win64.zip b67ff8becd203502190ec42ac7787c24c2cd3325ed7700485fe7a1c83d2a7957 || goto failed
call :unpack OpenSSH-Win64.zip openssh OpenSSH-Win64 || goto failed
set "PATH=%TOOLS%\git\cmd;%TOOLS%\uv;%PATH%"

rem BMO's release key, the same as installer\allowed_signers.
if defined BEMO_ALLOWED_SIGNERS (copy /y "%BEMO_ALLOWED_SIGNERS%" "%SIGNERS%" >nul || goto failed) else (
  > "%SIGNERS%" echo bmo-release namespaces="git" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIENbd82nTHUWl9gP4fhmz2yBDd3LU6dy3M2jS4hRNlBG BMO release key
)
echo Copying BMO from GitHub...
if not exist "%BMO_HOME%\bemo\.git" (git clone --quiet --no-checkout "%REPO%" "%BMO_HOME%\bemo" || goto failed)
cd /d "%BMO_HOME%\bemo" || goto failed
git fetch --quiet --tags --force origin || goto failed
set "TAG="
for /f "delims=" %%t in ('git tag --list "v*" --sort=-v:refname') do if not defined TAG (
  git -c gpg.format=ssh -c "gpg.ssh.allowedSignersFile=%SIGNERS%" -c "gpg.ssh.program=%TOOLS%\openssh\ssh-keygen.exe" verify-tag "%%t" >nul 2>&1 && set "TAG=%%t"
)
if not defined TAG goto unsigned
echo BMO %TAG% (his signature checked)
git -c advice.detachedHead=false checkout --quiet --force --detach "%TAG%" || goto failed

echo Making BMO's Python...
set "UV_PYTHON_INSTALL_DIR=%BMO_HOME%\python"
set "UV_CACHE_DIR=%DL%\uv"
rem 3.12.16, as BMO runs on Linux; nothing of it outside his folder (no python3.12.exe on PATH, no registry entry)
uv python install 3.12.16 --no-bin --no-registry || goto failed
if not exist ".venv\Scripts\python.exe" (uv venv --seed --managed-python --python 3.12.16 .venv || goto failed)
".venv\Scripts\python.exe" -X utf8 installer\windows_setup.py install || goto failed
pause
exit /b 0

:fetch
rem %1 address, %2 file name, %3 SHA-256. A download that stopped goes on from where it stopped. Its name, then
rem curl's bar, not its table of numbers (2026-12-24).
call :matches "%DL%\%~2" %3 && exit /b 0
call :matches "%DL%\%~2.part" %3 && (move /y "%DL%\%~2.part" "%DL%\%~2" >nul & exit /b 0)
echo %~2
curl.exe -fL -# --retry 5 --retry-all-errors --connect-timeout 20 -C - -o "%DL%\%~2.part" "%~1" || exit /b 1
call :matches "%DL%\%~2.part" %3 || (del "%DL%\%~2.part" & echo %~2 didn't match its published checksum, so it wasn't used.& exit /b 1)
move /y "%DL%\%~2.part" "%DL%\%~2" >nul
exit /b 0

:matches
rem %1 file, %2 SHA-256: certutil writes the file's on its second line (with spaces between bytes on older Windows).
if not exist "%~1" exit /b 1
set "GOT="
for /f "skip=1 delims=" %%h in ('certutil -hashfile "%~1" SHA256') do if not defined GOT set "GOT=%%h"
if not defined GOT exit /b 1
set "GOT=%GOT: =%"
if /i "%GOT%"=="%~2" exit /b 0
exit /b 1

:unpack
rem %1 zip in downloads, %2 folder in tools, %3 the zip's own top folder (left out), if it has one
if exist "%TOOLS%\%~2" rmdir /s /q "%TOOLS%\%~2"
if "%~3"=="" (
  mkdir "%TOOLS%\%~2" && tar -xf "%DL%\%~1" -C "%TOOLS%\%~2" || exit /b 1
) else (
  if exist "%TOOLS%\%~3" rmdir /s /q "%TOOLS%\%~3"
  tar -xf "%DL%\%~1" -C "%TOOLS%" && move "%TOOLS%\%~3" "%TOOLS%\%~2" >nul || exit /b 1
)
exit /b 0

:unsigned
echo.
echo BMO's newest release on GitHub doesn't have his signature, so it wasn't installed.
pause
exit /b 1

:failed
echo.
echo Something went wrong (above). Run install-windows.cmd again: it goes on from where it stopped.
pause
exit /b 1
