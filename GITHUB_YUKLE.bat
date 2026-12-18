@echo off
setlocal EnableExtensions DisableDelayedExpansion
title Ardenix Gerber Viewer - GitHub Upload
pushd "%~dp0" || goto :error
where git >nul 2>&1
if errorlevel 1 (
  echo HATA: Git for Windows gerekli. https://git-scm.com/download/win
  goto :fail
)
where py >nul 2>&1
if not errorlevel 1 (
  py -3 "%~dp0github_upload.py"
) else (
  where python >nul 2>&1
  if errorlevel 1 (
    echo HATA: Python 3 gerekli.
    goto :fail
  )
  python "%~dp0github_upload.py"
)
if errorlevel 1 goto :fail
popd
pause
exit /b 0
:fail
popd
:error
echo Islem tamamlanamadi. Yukaridaki mesaji kontrol edin.
pause
exit /b 1
