@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0\.."

echo ========================================================
echo   雙語學習手札｜YouTube 字幕全自動抓取工具（0 AI 額度）
echo ========================================================
echo.
set /p YT_URL=請貼上 YouTube 影片或播放清單網址：
if "%YT_URL%"=="" (
  echo 未輸入網址，已結束。
  pause
  exit /b 0
)

echo.
echo 請選擇目標外語（嚴格避開中文翻譯字幕）：
echo   1. 英文 (en)
echo   2. 日文 (ja)
echo   3. 自動偵測英/日 (both)
set /p LANG_CHOICE=請輸入 1 / 2 / 3（預設 3）：
set LANG_FLAG=both
if "%LANG_CHOICE%"=="1" set LANG_FLAG=en
if "%LANG_CHOICE%"=="2" set LANG_FLAG=ja

echo.
set /p AUTO_W=若影片無 CC 字幕，是否自動用本機 Whisper 離線轉錄？(Y/N，預設 Y)：
set W_FLAG=--auto-whisper
if /I "%AUTO_W%"=="N" set W_FLAG=

echo.
"%~dp0.venv\Scripts\python.exe" "%~dp0run_pipeline.py" "%YT_URL%" --lang %LANG_FLAG% %W_FLAG%
echo.
echo ========================================================
echo 完成！字幕已存於 study\raw_subs\
echo ========================================================
pause
