@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
rem O ambiente fica num caminho curto: o SDK da ElevenLabs tem arquivos com nomes
rem longos demais para o limite padrao de 260 caracteres do Windows.
if not defined ASSISTENTE_DADOS set "ASSISTENTE_DADOS=%USERPROFILE%\.assistente-de-voz"
set "VENV=%ASSISTENTE_DADOS%\venv"
set "PY=%VENV%\Scripts\python.exe"

if not exist "%PY%" (
  echo Preparando o assistente pela primeira vez. Pode levar alguns minutos.
  py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" 2>nul || (
    echo.
    echo Instale o Python 3.11 ou mais novo em https://www.python.org/downloads/ e abra este arquivo de novo.
    pause
    exit /b 1
  )
  py -3 -m venv "%VENV%" || goto :falhou
)
fc /b requirements.txt "%VENV%\instalado.txt" >nul 2>nul || (
  "%PY%" -m pip install --disable-pip-version-check --quiet -r requirements.txt || goto :falhou
  copy /y requirements.txt "%VENV%\instalado.txt" >nul
)
"%PY%" -m app
if errorlevel 1 pause
exit /b

:falhou
echo.
echo A instalacao falhou. Verifique a internet e abra este arquivo de novo.
pause
exit /b 1
