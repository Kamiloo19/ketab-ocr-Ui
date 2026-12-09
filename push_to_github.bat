@echo off
setlocal EnableExtensions
chcp 65001 >nul
title Push Ketab OCR 98 dashboard to GitHub
cd /d "%~dp0"

set "DEFAULT_REPO=ketab-ocr-dashboard"
set "DESCRIPTION=Retro 90s web dashboard for ketab-ocr: Persian OCR for scanned PDFs and images, fully offline"

echo ============================================================
echo   Push this folder to GitHub
echo   %CD%
echo ============================================================
echo.

rem ---------------------------------------------------------------- git present?
where git >nul 2>nul
if errorlevel 1 goto nogit

rem ---------------------------------------------------------------- repository
if exist ".git" goto haverepo
git init -b main >nul 2>nul
if errorlevel 1 git init >nul
git symbolic-ref HEAD refs/heads/main
echo [+] New git repository created.
:haverepo

rem ---------------------------------------------------------------- who am I?
git config user.name >nul 2>nul
if not errorlevel 1 goto haveuser
echo Git does not know your name yet. It is written on every commit.
set "GNAME="
set /p "GNAME=  Your name: "
git config --global user.name "%GNAME%"
:haveuser
git config user.email >nul 2>nul
if not errorlevel 1 goto haveemail
set "GMAIL="
set /p "GMAIL=  Your GitHub email: "
git config --global user.email "%GMAIL%"
:haveemail

rem ---------------------------------------------------------------- commit
git add -A
git diff --cached --quiet
if not errorlevel 1 goto nothingnew
git rev-parse --verify HEAD >nul 2>nul
if errorlevel 1 (set "MSG=Ketab OCR 98: retro dashboard for ketab-ocr") else (set "MSG=Update dashboard")
git commit -q -m "%MSG%" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>" -m "Claude-Session: https://claude.ai/code/session_01MmtEQMyvx7uSJAzE3KnfgX"
if errorlevel 1 goto failed
echo [+] Committed: %MSG%
goto remote
:nothingnew
echo [=] No new changes to commit.

rem ---------------------------------------------------------------- where to push
:remote
for /f "delims=" %%b in ('git rev-parse --abbrev-ref HEAD') do set "BRANCH=%%b"
git remote get-url origin >nul 2>nul
if not errorlevel 1 goto push

rem First push: create the GitHub repository with the GitHub CLI when it is installed and signed in.
where gh >nul 2>nul
if errorlevel 1 goto manual
gh auth status >nul 2>nul
if errorlevel 1 goto manual
echo.
set "REPO=%DEFAULT_REPO%"
set /p "REPO=Repository name [%DEFAULT_REPO%]: "
gh repo create "%REPO%" --public --description "%DESCRIPTION%" --source . --remote origin --push
if errorlevel 1 goto failed
goto done

:manual
echo.
echo  A GitHub page opens in your browser:
echo    1. Click "Create repository". Leave README, .gitignore and license EMPTY.
echo    2. Copy the HTTPS address it shows, like https://github.com/USERNAME/%DEFAULT_REPO%.git
echo.
start "" "https://github.com/new?name=%DEFAULT_REPO%&visibility=public"
:askurl
set "URL="
set /p "URL=Paste the repository address here and press Enter: "
if not defined URL goto askurl
set "URL=%URL:"=%"
git remote add origin "%URL%"
if errorlevel 1 goto failed

:push
echo.
echo [^>] Pushing branch %BRANCH% ... a GitHub sign-in window may appear the first time.
git push -u origin "%BRANCH%"
if not errorlevel 1 goto done

rem The GitHub repository already has commits (for example a LICENSE or README made with it): merge them in.
echo.
echo [~] GitHub already has files this folder does not have. Merging them in, then pushing again...
git fetch origin
if errorlevel 1 goto failed
git merge "origin/%BRANCH%" --allow-unrelated-histories --no-edit -X ours -m "Merge files already on GitHub" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>" -m "Claude-Session: https://claude.ai/code/session_01MmtEQMyvx7uSJAzE3KnfgX"
if errorlevel 1 goto failed
git push -u origin "%BRANCH%"
if errorlevel 1 goto failed

:done
echo.
echo ============================================================
for /f "delims=" %%u in ('git remote get-url origin') do set "ORIGIN=%%u"
echo   Done! Your code is on GitHub:
echo   %ORIGIN%
echo ============================================================
set "WEB=%ORIGIN:.git=%"
if /i "%WEB:~0,4%"=="http" start "" "%WEB%"
goto end

:nogit
echo [!] git was not found. Install Git for Windows from https://git-scm.com/download/win
echo     then run this file again.
goto end

:failed
echo.
echo [!] Something went wrong - read the message above.
echo     Running this file again is safe: it continues where it stopped.
echo     If the repository address you pasted was wrong, run:  git remote remove origin

:end
echo.
pause
