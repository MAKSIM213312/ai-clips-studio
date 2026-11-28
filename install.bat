@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title AI Clips Studio - установка
echo ==============================================
echo   AI Clips Studio - установка
echo ==============================================
echo.

rem ---------- 1. Python ----------
set "PY="
py -3.11 --version >nul 2>&1 && set "PY=py -3.11"
if not defined PY (
  python --version >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo [!] Python не найден. Пробую установить Python 3.11 через winget...
  winget install -e --id Python.Python.3.11 --accept-source-agreements --accept-package-agreements
  py -3.11 --version >nul 2>&1 && set "PY=py -3.11"
)
if not defined PY (
  echo [X] Установите Python 3.11 вручную: https://www.python.org/downloads/
  echo     При установке поставьте галочку "Add python.exe to PATH". Затем запустите install.bat снова.
  pause
  exit /b 1
)
echo [1/4] Python найден: %PY%

rem ---------- 2. Виртуальное окружение и библиотеки ----------
if not exist ".venv\Scripts\python.exe" (
  %PY% -m venv .venv || (echo [X] Не удалось создать окружение & pause & exit /b 1)
)
echo [2/4] Устанавливаю библиотеки (5-10 минут)...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt || (echo [X] Ошибка установки библиотек & pause & exit /b 1)
rem загрузчик видео обновляем всегда — YouTube часто меняет сайт
".venv\Scripts\python.exe" -m pip install --upgrade "yt-dlp[default]" deno >nul

rem ---------- 3. FFmpeg ----------
if exist "tools\ffmpeg\bin\ffmpeg.exe" (
  echo [3/4] FFmpeg уже установлен
) else (
  echo [3/4] Скачиваю FFmpeg ^(gyan.dev, ~90 МБ^)...
  if not exist tools mkdir tools
  powershell -NoProfile -ExecutionPolicy Bypass -Command ^
    "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue';" ^
    "Invoke-WebRequest -Uri 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip' -OutFile 'tools\ffmpeg.zip';" ^
    "Expand-Archive -Path 'tools\ffmpeg.zip' -DestinationPath 'tools\ffmpeg_tmp' -Force;" ^
    "$d = Get-ChildItem 'tools\ffmpeg_tmp' -Directory | Select-Object -First 1;" ^
    "if (Test-Path 'tools\ffmpeg') { Remove-Item 'tools\ffmpeg' -Recurse -Force };" ^
    "Move-Item $d.FullName 'tools\ffmpeg'; Remove-Item 'tools\ffmpeg_tmp' -Recurse -Force; Remove-Item 'tools\ffmpeg.zip' -Force"
  if not exist "tools\ffmpeg\bin\ffmpeg.exe" (
    echo [!] Не удалось скачать FFmpeg автоматически.
    echo     Скачайте ffmpeg-release-essentials.zip с https://www.gyan.dev/ffmpeg/builds/
    echo     и распакуйте так, чтобы был файл tools\ffmpeg\bin\ffmpeg.exe
  )
)

rem ---------- 4. Настройки и ярлык ----------
if not exist ".env" copy ".env.example" ".env" >nul
echo [4/4] Создаю ярлык на рабочем столе...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\AI Clips Studio.lnk');" ^
  "$s.TargetPath='%~dp0.venv\Scripts\pythonw.exe'; $s.Arguments='main.py'; $s.WorkingDirectory='%~dp0';" ^
  "$s.IconLocation='%~dp0assets\icon.ico'; $s.Save()"

echo.
echo ==============================================
echo   Готово! Запускайте ярлык "AI Clips Studio" на рабочем столе
echo   или файл run.bat
echo ==============================================
pause
