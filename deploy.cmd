@echo off
setlocal
pushd "%~dp0" || exit /b 1
docker info >nul 2>&1 || goto :docker
docker compose version >nul 2>&1 || goto :docker
if exist ".env" goto :deploy
powershell.exe -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; $rng=[Security.Cryptography.RandomNumberGenerator]::Create(); function New-Secret { $b=New-Object byte[] 24; $rng.GetBytes($b); [BitConverter]::ToString($b).Replace('-','').ToLowerInvariant() }; $lines=Get-Content -LiteralPath '.env.example' | ForEach-Object { if ($_ -match '^(ADMIN_PASSWORD|ONLYOFFICE_JWT_SECRET)=$') { $_ + (New-Secret) } else { $_ } }; $lines | Out-File -LiteralPath '.env' -Encoding ascii -NoClobber"
if errorlevel 1 goto :failed
:deploy
docker compose --env-file .env -f compose.yaml config --quiet || goto :failed
docker compose --env-file .env -f compose.yaml build || goto :failed
set "legacy="
set "oldeditor="
for /f "tokens=1,2,3" %%a in ('docker compose --env-file .env -f compose.yaml ps -a --format "{{.Service}} {{.ID}} {{.State}}"') do (
  if "%%a"=="files" if "%%c"=="running" (
    docker exec %%b python -Bc "from pathlib import Path; from nexus.database import connect_database; from nexus.database_switch import check_idle; import sys; sys.exit(0 if check_idle(connect_database(Path('/data'))) else 1)" || (echo Check failed. Save and close active documents before upgrading. & goto :failed)
  )
  if "%%a"=="files" set "legacy=%%b"
  if "%%a"=="oo" set "oldeditor=%%b"
)
if defined oldeditor set "legacy=%legacy% %oldeditor%"
if defined legacy (
  docker stop %legacy% || goto :failed
  docker rm %legacy% || goto :failed
)
docker compose --env-file .env -f compose.yaml up -d --no-build --wait --wait-timeout 300 || goto :failed
docker compose --env-file .env -f compose.yaml exec -T server python -c "import os,urllib.request as u; u.urlopen('http://editor/ready',timeout=10); print('Workspace: '+os.environ['APP_ORIGIN']+'/workspace')" || goto :failed
echo LAN access: replace 127.0.0.1 with the server address and keep the same port.
echo Ready. See ADMIN_USERNAME and ADMIN_PASSWORD in .env.
popd
pause
exit /b 0
:docker
echo Start Docker Desktop in Linux containers mode with Docker Compose.
goto :error
:failed
echo Deployment failed. See the error above. Your data volume has been retained.
:error
popd
pause
exit /b 1
