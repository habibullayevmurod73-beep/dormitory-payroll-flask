@echo off
chcp 65001 >nul
title Murod Hisob-kitob
cd /d "%~dp0"
echo.
echo  Murod Hisob-kitob ishga tushmoqda...
echo  Bu oynani YOPMANG - yopsangiz dastur to'xtaydi.
echo.
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /c:"IPv4"') do echo  Boshqa kompyuterdan:  http://%%a:8090
echo.
start "" http://localhost:8090
python app.py
pause
