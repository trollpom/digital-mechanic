# MotorMind AI на Windows

Свой ПК может служить конкурсным стендом. Docker Desktop с WSL 2 запускает Linux-контейнеры приложения и обеих заглушек. Tailscale Funnel даёт публичный HTTPS-адрес, доступный жюри без аккаунта Tailscale. Сам Compose проверен на Linux, запуск на Windows отдельно не проверялся. [Docker Desktop для Windows](https://docs.docker.com/desktop/setup/install/windows-install/) · [Tailscale Funnel](https://tailscale.com/docs/features/tailscale-funnel)

## Запуск на ПК

1. Установите Docker Desktop на поддерживаемой сборке Windows 11 или Windows 10 с аппаратной виртуализацией и WSL 2. Если Ubuntu ещё нет, в PowerShell от администратора выполните `wsl --install -d Ubuntu-24.04`, перезагрузитесь по запросу и проверьте `wsl -l -v`. Для Ubuntu должна отображаться версия 2. В Docker Desktop выберите Linux-контейнеры и включите интеграцию с Ubuntu в **Settings → Resources → WSL Integration**. [Ubuntu в WSL 2](https://documentation.ubuntu.com/wsl/latest/guides/install-ubuntu-wsl2/) · [Интеграция Docker с WSL](https://docs.docker.com/desktop/features/wsl/)
2. В терминале Ubuntu выполните команды ниже. Каталог в домашней папке WSL хранит SQLite и материалы на файловой системе Linux. [Хранение файлов в WSL](https://docs.docker.com/desktop/features/wsl/best-practices/)

   ```bash
   sudo apt-get update
   sudo apt-get install -y git python3
   cd ~
   git clone https://github.com/trollpom/digital-mechanic.git
   cd digital-mechanic
   python3 -m scripts.prepare_inputs --download
   mkdir -p runtime
   test -f .env || cp .env.example .env
   chmod 600 .env
   ```

3. Откройте `.env` в редакторе и задайте `SECURE_COOKIES=true` для публичного HTTPS-стенда, а также `DEEPSEEK_API_KEY` для полной демонстрации. До получения ключа можно проверить запуск приложения и заглушек. Затем выполните команды сборки и запуска в том же терминале Ubuntu.

   ```bash
   export MOTORMIND_UID="$(id -u)" MOTORMIND_GID="$(id -g)"
   docker compose build web
   docker compose up -d --no-build --pull never --wait --wait-timeout 120
   docker compose ps
   ```

4. Из PowerShell на Windows выполните `Invoke-RestMethod http://127.0.0.1:8000/api/health`. Ожидается `status: ok`, а для полной демонстрации ещё и `model_configured: true`. Если порт 8000 занят, укажите свободный `MOTORMIND_PORT` в `.env` и используйте его при проверке и запуске Funnel. [Порты Docker Desktop](https://docs.docker.com/desktop/features/networking/)

## Публичный HTTPS

Установите Tailscale **на Windows** и войдите в аккаунт. В PowerShell от администратора запустите следующие команды. При первом запуске Tailscale предложит разрешить Funnel и HTTPS в вашей сети. [Tailscale для Windows](https://tailscale.com/docs/install/windows) · [Команда Funnel](https://tailscale.com/docs/reference/tailscale-cli/funnel)

```powershell
tailscale funnel --bg http://127.0.0.1:8000
tailscale funnel status
```

Возьмите выданный HTTPS-адрес `*.ts.net`. Проверьте его с телефона через мобильную сеть и в приватном окне. Откройте сайт, `/api/health` и страницу PDF по ссылке из ответа. С подключённой моделью пройдите сценарии из [README](../README.md#демонстрация).

Этот адрес уже обслуживает интерфейс и API. Если нужен отдельный интерфейс в Vercel, подключите каталог `web` и направьте rewrite `/api/:path*` на `https://<адрес-funnel>/api/:path*`. Тогда в `.env` сервера укажите `PUBLIC_PDF_ORIGIN=https://<адрес-funnel>` и повторите `docker compose up -d`. Ссылки на PDF пойдут напрямую через Funnel. [Внешние rewrites Vercel](https://vercel.com/docs/routing/rewrites)

## Доступность стенда

На конкурсный период оставьте ПК подключённым к питанию и интернету, отключите сон и гибернацию от сети и оставьте сеанс Windows открытым. Экран можно заблокировать. Включите запуск Docker Desktop при входе в систему. После перезагрузки войдите в Windows и проверьте `docker compose ps`, `tailscale funnel status` и публичный `/api/health`. Файлы SQLite сохраняются в `runtime/`. [Энергопитание Windows](https://support.microsoft.com/en-us/windows/experience/power-battery/power-settings-in-windows-11) · [Автозапуск Docker Desktop](https://docs.docker.com/desktop/settings-and-maintenance/settings/) · [Требования к доступности](REQUIREMENTS.md#матрица-обязательных-требований)
