# Локальный запуск на Windows

Нужны Python 3.12, Node.js 24 и Poppler. Проверьте в PowerShell:

```powershell
python --version
node --version
pdftotext -v
```

После установки Poppler его каталог с `pdftotext.exe` должен быть в PATH. Откройте новый терминал, если меняли PATH.

## Подготовка

В каталоге проекта:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m scripts.prepare_inputs --download
npm --prefix web ci
npm --prefix web run build
Copy-Item .env.example .env
```

Впишите ключ DeepSeek в серверный файл `.env`. Не добавляйте этот файл в Git. Для локального HTTP оставьте `SECURE_COOKIES=false`.

## Запуск

```powershell
$env:NO_PROXY = "127.0.0.1,localhost"
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m scripts.run_local
```

Откройте [localhost:8000](http://127.0.0.1:8000). Команда готовит индекс и запускает приложение с двумя Mock API. Терминал должен оставаться открытым; остановка — `Ctrl+C`.

При занятых портах:

```powershell
.\.venv\Scripts\python.exe -m scripts.run_local --port 8080 --ml-port 8101 --toir-port 8102
```

## Проверка

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests input/_prepared/tests
.\.venv\Scripts\python.exe -m scripts.benchmark_knowledge
.\.venv\Scripts\python.exe -m scripts.verify_stand --base-url http://127.0.0.1:8000 --with-model
```

Для внешнего HTTPS-доступа используется отдельный reverse proxy или туннель. Серверные ключи остаются на хосте; для такого режима включайте `SECURE_COOKIES=true`. Временный адрес стенда не является постоянным хостингом.
