@echo off
cd /d "%~dp0"
set "PY_CMD=python"
where py >nul 2>nul
if not errorlevel 1 set "PY_CMD=py -3"
%PY_CMD% -c "import server; s=server.rar_backend_status(); print('RAR BACKEND:', s['preferred']); print('7-ZIP:', s['7zip'] or 'BULUNAMADI'); print('WINRAR/UNRAR:', s['unrar'] or 'BULUNAMADI'); print('Bulunamadi ise 7-Zip veya WinRAR programini kurun, Ardenix sunucusunu yeniden baslatin.')"
pause
