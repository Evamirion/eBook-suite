@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
    echo [LOI] Chua tim thay moi truong ao .venv dung chung!
    echo Vui long chay file install.bat truoc.
    pause
    exit /b 1
)

:menu
cls
echo ============================================
echo          CHAY NHANH UNG DUNG eNovel
echo ============================================
echo   1. Novel Translator (Dich truyen TXT/EPUB)
echo   2. Rule Name Extract (Trich xuat Name)
echo   3. Rule Suggester (Tao quy tac trich xuat)
echo   4. Dict Editor (Chinh sua tu dien TXT/MD)
echo   0. Thoat
echo ============================================
choice /c 12340 /n /m "Chon ung dung muon mo [0-4]: "

if errorlevel 5 exit /b 0
if errorlevel 4 (
    wscript.exe "//Nologo" "%~dp0Run_Dict_Editor.vbs"
    exit /b 0
)
if errorlevel 3 (
    wscript.exe "//Nologo" "%~dp0Run_Rule_Suggester.vbs"
    exit /b 0
)
if errorlevel 2 (
    wscript.exe "//Nologo" "%~dp0Run_Rule_Name_Extract.vbs"
    exit /b 0
)
if errorlevel 1 (
    wscript.exe "//Nologo" "%~dp0Run_Novel_Translator.vbs"
    exit /b 0
)
