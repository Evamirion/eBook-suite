@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   CAI DAT MOI TRUONG AO .venv DUNG CHUNG - eNovel Suite
echo ============================================================
echo.

set "PY_CMD="

for /f "delims=" %%r in ('py -3.12 -c "import sys; print('OK_PY')" 2^>nul') do (
    if "%%r"=="OK_PY" if not defined PY_CMD set "PY_CMD=py -3.12"
)
for /f "delims=" %%r in ('py -3.11 -c "import sys; print('OK_PY')" 2^>nul') do (
    if "%%r"=="OK_PY" if not defined PY_CMD set "PY_CMD=py -3.11"
)
for /f "delims=" %%r in ('py -3.10 -c "import sys; print('OK_PY')" 2^>nul') do (
    if "%%r"=="OK_PY" if not defined PY_CMD set "PY_CMD=py -3.10"
)
for /f "delims=" %%r in ('py -c "import sys; print('OK_PY')" 2^>nul') do (
    if "%%r"=="OK_PY" if not defined PY_CMD set "PY_CMD=py"
)
for /f "delims=" %%r in ('python -c "import sys; print('OK_PY')" 2^>nul') do (
    if "%%r"=="OK_PY" if not defined PY_CMD set "PY_CMD=python"
)

if not defined PY_CMD goto no_python

echo [0/4] Python duoc chon: %PY_CMD%
%PY_CMD% --version

if not exist ".venv\Scripts\python.exe" goto create_venv
echo [1/4] Kiem tra .venv hien co...
".venv\Scripts\python.exe" -c "import bs4, PySide6, customtkinter" >nul 2>&1
if not errorlevel 1 goto upgrade_pip
echo       .venv cu thieu thu vien, dang tao lai .venv sach...
rmdir /s /q ".venv"

:create_venv
echo [1/4] Dang tao moi truong ao .venv bang %PY_CMD%...
%PY_CMD% -m venv .venv
if not exist ".venv\Scripts\python.exe" goto venv_fail

:upgrade_pip
echo [2/4] Dang nang cap pip...
".venv\Scripts\python.exe" -m pip install --upgrade pip

echo.
echo [3/4] Dang cai dat cac thu vien giao dien va xu ly file co ban...
".venv\Scripts\python.exe" -m pip install "numpy" "beautifulsoup4>=4.12.3" "ebooklib>=0.18" "charset-normalizer>=3.3.2" "requests>=2.31.0" "customtkinter>=5.2.2" "PySide6"
if errorlevel 1 echo [CANH BAO] Co loi khi cai nhom thu vien co ban!

echo.
echo [4/4] Dang cai dat tung thu vien AI / NLP...
set "FAILED_PKGS="
for %%p in (ctranslate2 sentencepiece transformers huggingface_hub onnxruntime optimum MNN spacy ginza ja-ginza) do (
    echo --- Dang cai %%p ---
    ".venv\Scripts\python.exe" -m pip install %%p || call set "FAILED_PKGS=%%FAILED_PKGS%% %%p"
)

echo.
echo [Tuy chon] Neu ban dung model GGUF - Hunyuan MT trong Novel Translator,
echo ban co muon cai them llama-cpp-python CPU khong?
choice /c YN /n /m "Chon Y de cai, N de bo qua: "
if errorlevel 2 goto summary
".venv\Scripts\python.exe" -m pip install llama-cpp-python --only-binary=llama-cpp-python --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu

:summary
echo.
echo ============================================================
if not defined FAILED_PKGS goto all_ok
echo [LUU Y] Cac goi sau khong cai duoc:%FAILED_PKGS%
echo Thuong do phien ban Python qua moi chua co wheel, vd Python 3.15.
echo Neu can cac goi AI/NLP nay, ban co the chay: py install 3.12
echo roi xoa .venv va chay lai install.bat.
goto done_msg

:all_ok
echo   CAI DAT HOAN TAT 100%%!

:done_msg
echo   Hay chay run.bat hoac cac file Run_*.vbs de mo ung dung.
echo ============================================================
pause
exit /b 0

:no_python
echo [LOI] Khong tim thay Python tren may. Vui long cai Python 3.11 hoac 3.12!
pause
exit /b 1

:venv_fail
echo [LOI] Khong tao duoc .venv!
pause
exit /b 1
