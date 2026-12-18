@echo off
cd /d "%~dp0"

where py >nul 2>nul
if not errorlevel 1 (
  set "PY_CMD=py -3"
) else (
  where python >nul 2>nul
  if errorlevel 1 (
    echo Python bulunamadi. Lutfen Python 3 kurulu oldugundan emin ol.
    pause
    exit /b 1
  )
  set "PY_CMD=python"
)

%PY_CMD% -c "import reportlab; from PIL import Image" >nul 2>nul
if errorlevel 1 (
  echo PDF rapor bilesenleri kuruluyor...
  %PY_CMD% -m pip install -r requirements.txt
  if errorlevel 1 (
    echo PDF kutuphaneleri kurulamadi. Internet baglantisini ve pip kurulumunu kontrol edin.
    pause
    exit /b 1
  )
)

REM RAR archive reader (7-Zip or Windows 11 tar.exe is also required).
%PY_CMD% -c "import rarfile" >nul 2>nul
if errorlevel 1 (
  echo [BILGI] RAR destegi kuruluyor...
  %PY_CMD% -m pip install "rarfile>=4.2,<5"
  if errorlevel 1 echo [UYARI] RAR kutuphanesi kurulamadi; Viewer/ZIP yine calisacak.
)

REM Optional JSON performance accelerator. Ardenix falls back safely if installation is unavailable.
%PY_CMD% -c "import orjson" >nul 2>nul
if errorlevel 1 (
  echo Gerber performans hizlandiricisi kuruluyor...
  %PY_CMD% -m pip install "orjson>=3.10,<4" >nul 2>nul
  if errorlevel 1 (
    echo Uyari: orjson kurulamadi; standart JSON motoru ile devam ediliyor.
  )
)

set "PORT="
for /L %%P in (8090,1,8099) do (
  %PY_CMD% -c "import socket,sys; s=socket.socket(); sys.exit(1 if s.connect_ex(('127.0.0.1', int(sys.argv[1]))) == 0 else 0)" %%P >nul 2>nul
  if not errorlevel 1 (
    set "PORT=%%P"
    goto port_found
  )
)

echo 8090-8099 arasinda bos port bulunamadi.
pause
exit /b 1

:port_found
echo Ardenix Gerber Viewer is starting at http://127.0.0.1:%PORT%
start "" "http://127.0.0.1:%PORT%"
%PY_CMD% server.py
pause
