@echo off
REM Renders the A2 poster to PNG at print quality using Edge.
REM Double-click this file. The PNG appears next to it.

setlocal
cd /d "%~dp0"

set EDGE=C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe
if not exist "%EDGE%" set EDGE=C:\Program Files\Microsoft\Edge\Application\msedge.exe
if not exist "%EDGE%" (
  echo Could not find Microsoft Edge. Open BART_Poster_A2.svg in any browser instead.
  pause
  exit /b 1
)

echo Rendering screen-quality PNG  2245 x 1587 ...
"%EDGE%" --headless --disable-gpu --hide-scrollbars --screenshot="BART_Poster_A2.png" --window-size=2245,1587 "BART_Poster_A2.svg"

echo Rendering print-quality PNG   4490 x 3174  (200 dpi) ...
"%EDGE%" --headless --disable-gpu --hide-scrollbars --force-device-scale-factor=2 --screenshot="BART_Poster_A2_print.png" --window-size=2245,1587 "BART_Poster_A2.svg"

echo.
if exist "BART_Poster_A2.png" (
  echo Done. Created:
  echo    BART_Poster_A2.png         - for Word, slides, email
  echo    BART_Poster_A2_print.png   - for printing
) else (
  echo Rendering failed. Open BART_Poster_A2.svg in a browser and use Ctrl+P instead.
)
echo.
pause
