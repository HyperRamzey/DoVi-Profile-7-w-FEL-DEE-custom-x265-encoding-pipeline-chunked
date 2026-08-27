@echo off
setlocal enabledelayedexpansion
title DV Profile 7 encode (external patman x265)

REM ---------------------------------------------------------------------------
REM Interactive launcher for encode_dvmezz_to_dv7_custom_x265.py.
REM Prompts for the ProRes mezzanine and the Resolve Dolby Vision master XML,
REM derives output names from the source basename, and runs the encode with the
REM standard tuning (map_to_1000_nits_with_fel, auto-chunk, temp on G:\dv_temp).
REM Drag-and-drop a file onto the prompt or paste its path (quotes are fine).
REM ---------------------------------------------------------------------------

REM --- Fixed tool locations (edit here if your install moves) ---
set "SCRIPT_DIR=%~dp0"
set "PYSCRIPT=%SCRIPT_DIR%encode_dvmezz_to_dv7_custom_x265.py"
set "X265=G:\2Stuff2Furious\StaxRip-v2.52.4-x64\Apps\Encoders\x265\x265.exe"
set "USECASE=map_to_1000_nits_with_fel"

echo(
echo === Dolby Vision Profile 7 encode ===
echo(

set "TESTFLAG="
set /p "TESTMODE=Run in test mode (one chunk only)? [Y/n]  "
if /i "%TESTMODE%"=="n" (
    REM keep TESTFLAG empty
) else (
    set "TESTFLAG=--test"
)

:ASK_SOURCE
set "SRC="
set /p "SRC=Source mezzanine (ProRes .mov):  "
REM strip surrounding quotes if the user pasted a quoted path
set "SRC=%SRC:"=%"
if "%SRC%"=="" (
    echo   ^> No path entered. Try again.
    goto ASK_SOURCE
)
if not exist "%SRC%" (
    echo   ^> File not found: "%SRC%"
    goto ASK_SOURCE
)

:ASK_XML
set "XML="
set /p "XML=Dolby master metadata (.xml):     "
set "XML=%XML:"=%"
if "%XML%"=="" (
    echo   ^> No path entered. Try again.
    goto ASK_XML
)
if not exist "%XML%" (
    echo   ^> File not found: "%XML%"
    goto ASK_XML
)

REM --- Derive output names from the source basename, next to the source ---
set "SRCDIR=%~dp1"
for %%I in ("%SRC%") do set "BASE=%%~nI"
for %%I in ("%SRC%") do set "OUTDIR=%%~dpI"
set "OUT=%OUTDIR%%BASE%_DV7.hevc"
set "OUTBL=%OUTDIR%%BASE%_DV7_BL.hevc"

echo(
echo   Source : "%SRC%"
echo   XML    : "%XML%"
echo   Output : "%OUT%"
echo   BL out : "%OUTBL%"
echo   Use-case: %USECASE%  (auto-chunk, clean-temp on)
echo(
set /p "GO=Proceed? [Y/n] "
if /i "%GO%"=="n" (
    echo Aborted.
    goto END
)

echo(
echo Launching encode...
echo(
python "%PYSCRIPT%" ^
    --x265 "%X265%" ^
    --input "%SRC%" ^
    --input-metadata "%XML%" ^
    --output "%OUT%" ^
    --output-bl "%OUTBL%" ^
    --use-case %USECASE% ^
    %TESTFLAG%

set "RC=%ERRORLEVEL%"
echo(
if "%RC%"=="0" (
    echo === Done. Exit code 0. Output: "%OUT%"
) else (
    echo === FAILED. Exit code %RC%. See messages above.
)

:END
echo(
pause
endlocal
