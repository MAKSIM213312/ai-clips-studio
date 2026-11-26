@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title AI Clips Studio - сборка EXE
if not exist ".venv\Scripts\python.exe" (
  echo Сначала запустите install.bat
  pause
  exit /b 1
)
echo [1/3] Устанавливаю PyInstaller...
".venv\Scripts\python.exe" -m pip install -r requirements-build.txt || (pause & exit /b 1)
if not exist "tools\ffmpeg\bin\ffmpeg.exe" (
  echo [X] Нет tools\ffmpeg\bin\ffmpeg.exe - запустите install.bat
  pause
  exit /b 1
)
echo [2/3] Собираю AI_Clips_Studio.exe (10-20 минут)...
".venv\Scripts\python.exe" -m PyInstaller AI_Clips_Studio.spec --noconfirm --clean || (echo [X] Ошибка сборки & pause & exit /b 1)
echo     Готово: dist\AI_Clips_Studio\AI_Clips_Studio.exe

echo [3/3] Собираю установщик...
set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%LocalAppData%\Programs\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" (
  echo [!] Inno Setup не найден - пробую установить через winget...
  winget install -e --id JRSoftware.InnoSetup --accept-source-agreements --accept-package-agreements
  set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
  if not exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%LocalAppData%\Programs\Inno Setup 6\ISCC.exe"
)
if exist "%ISCC%" (
  "%ISCC%" installer\AI_Clips_Studio.iss && echo     Установщик: installer\Output\AI_Clips_Studio_Setup.exe
) else (
  echo [!] Установите Inno Setup 6 ^(https://jrsoftware.org/isdl.php^) и запустите build.bat снова.
  echo     Программа уже собрана в dist\AI_Clips_Studio - её можно запускать и без установщика.
)
pause
