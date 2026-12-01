# EventRelay

Сервис надёжной доставки webhook: события сохраняются до отправки, получатели обрабатываются независимо, а каждая попытка доступна в панели диагностики.

**Python / FastAPI · PostgreSQL · RabbitMQ · React / TypeScript · Docker Compose**

Проект показывает полный путь от приёма события до восстановления после сбоя: транзакционный outbox, конкурентные обработчики с арендой задания, ограниченные повторы, подпись запроса и наблюдаемость. Это самостоятельный MVP; ограничения первой версии перечислены ниже.

## Что работает

- Проекты, отдельные API-ключи и подписки получателей на типы событий.
- Атомарное сохранение события, списка доставок и заданий outbox.
- Идемпотентный приём: одинаковый ключ и тело возвращают то же событие; изменённое тело даёт `409`.
- Доставка в отдельном worker, HMAC-SHA256, таймауты и повторные попытки.
- Ограничение частоты на получателя, восстановление истёкших аренд и ручной повтор завершённой доставки.
- Панель с реальными событиями, состояниями доставок, ответами получателей и историей попыток.
- JSON health checks, защищённый `/metrics`, сценарий управляемого отказа получателя.
- Два режима: SQLite без внешней инфраструктуры для знакомства; PostgreSQL + RabbitMQ для проверки распределённой обработки.

## Быстрый локальный запуск

Нужны **Python 3.11+** (или [uv](https://docs.astral.sh/uv/)) и **Node.js 22+ / npm**. Первый запуск устанавливает зависимости и собирает интерфейс. Скрипт запускает один API-процесс со встроенным worker, создаёт SQLite-файл и генерирует случайный admin token. Сервер слушает только `127.0.0.1`.

Пока `frontend/package-lock.json` отсутствует, установка использует `npm install`. После первого запуска с доступом к npm сохраните созданный lock-файл в репозитории: скрипты и Docker автоматически перейдут на `npm ci` для повторяемой установки.

Windows PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1
```

Linux / macOS:

```bash
bash scripts/dev.sh
```

Откройте **http://127.0.0.1:8000** и вставьте token из терминала. Для повторного запуска без установки и сборки:

```powershell
.\scripts\dev.ps1 -SkipInstall
```

```bash
SKIP_INSTALL=1 bash scripts/dev.sh
```

`Ctrl+C` останавливает сервер. Локальные данные остаются в `.eventrelay/local.db`. Чтобы использовать постоянный token, задайте `EVENTRELAY_ADMIN_TOKEN` в окружении до запуска. Не отправляйте его в репозиторий. Опция `-NoDemo` в PowerShell или `DEMO_MODE=false` в Bash отключает демонстрационный получатель и разрешение приватных URL.

## PostgreSQL + RabbitMQ

Нужны Docker Engine / Docker Desktop с Linux containers и Docker Compose v2.

1. Скопируйте `.env.example` в `.env`.
2. Заполните **разными** случайными значениями `EVENTRELAY_ADMIN_TOKEN`, `POSTGRES_PASSWORD`, `RABBITMQ_PASSWORD`. Для паролей БД и брокера используйте hex или буквенно-цифровые значения, чтобы не требовалось URL-кодирование.
3. Для локального демо явно задайте `EVENTRELAY_DEMO_MODE=true` и `EVENTRELAY_ALLOW_PRIVATE_URLS=true`.
4. Запустите:

```bash
docker compose up --build -d
docker compose ps
docker compose logs -f api worker
```

Сгенерировать одно значение можно командой:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

Интерфейс и API: **http://127.0.0.1:8000**, OpenAPI: **http://127.0.0.1:8000/docs**. Внешние порты PostgreSQL и RabbitMQ не публикуются. API и worker используют один образ, но работают отдельными процессами. Данные хранятся в именованных Docker volumes. `docker compose down` останавливает контейнеры, сохраняя данные.

## Демонстрация за пять минут

1. Войдите в панель и создайте демопроект кнопкой **Explore with real demo events**. Будут созданы реальные события, которые worker отправит встроенному получателю.
2. Переведите получателя в **503 errors** и отправьте небольшую пачку событий. Дождитесь неуспешной попытки: в истории появится HTTP `503`.
3. Верните режим **Healthy**. Повторные попытки завершатся успешно; если бюджет уже исчерпан, выполните **Replay**.
4. Переключите **Timeouts**: запросы превышают настроенный таймаут. Верните **Healthy**, изучите историю ошибок и повторов.
5. В Compose перезапустите worker во время обработки: `docker compose restart worker`. Незавершённые доставки возобновятся после истечения аренды.

На графике отображается реальная активность за 24 часа. Сразу после запуска большинство интервалов пустые; искусственных чисел в панели нет. Подробный сценарий и проверяемые ожидания: [docs/DEMO.md](docs/DEMO.md).

## API

Административные маршруты требуют `X-Admin-Token`. Публикация события также принимает `X-API-Key`, ограниченный одним проектом. Ключ проекта и секрет подписи получателя показываются только при создании — сохраните их сразу.

Примеры ниже для Bash; `$EVENTRELAY_ADMIN_TOKEN` — значение из вашего окружения:

```bash
curl -sS http://127.0.0.1:8000/api/v1/projects \
  -H "X-Admin-Token: $EVENTRELAY_ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"name":"My application"}'
```

Создать получателя (замените `PROJECT_ID` и URL на свои):

```bash
curl -sS http://127.0.0.1:8000/api/v1/endpoints \
  -H "X-Admin-Token: $EVENTRELAY_ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"project_id":"PROJECT_ID","name":"Reports","url":"https://your-public-host.example/webhooks","event_types":["report.ready"],"rate_limit_per_second":5}'
```

Опубликовать событие:

```bash
curl -i http://127.0.0.1:8000/api/v1/events \
  -H "X-API-Key: $EVENTRELAY_API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"project_id":"PROJECT_ID","event_type":"report.ready","idempotency_key":"report-42-v1","payload":{"report_id":42}}'
```

Новый event: `202`. Повтор с тем же ключом и содержимым: `200`, `duplicate=true`. Тот же ключ с другим содержимым: `409`. При публикации фиксируется список включённых получателей, подписанных на тип события; `*` означает все типы.

Состояния: `pending → in_flight → succeeded` либо `retry → in_flight`; после исчерпания попыток — `dead`. `POST /api/v1/deliveries/{id}/replay` создаёт новый цикл попыток для `dead` или `succeeded`. История сохраняется.

### Проверка подписи у получателя

EventRelay подписывает точные байты HTTP body. Подписываемая строка: `timestamp + "." + body`; заголовок `X-EventRelay-Signature` содержит `v1=<hex HMAC-SHA256>`. Дополнительно передаются `X-EventRelay-Id` и `X-EventRelay-Timestamp`.

```python
import hashlib
import hmac
import time

def verify(secret: str, timestamp: str, body: bytes, signature: str) -> bool:
    try:
        if abs(time.time() - int(timestamp)) > 300:
            return False
    except ValueError:
        return False
    expected = "v1=" + hmac.new(
        secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature)
```

Обрабатывайте `X-EventRelay-Id` идемпотентно: успешная обработка у получателя может повториться, если HTTP-ответ потерялся. Подпись и окно времени не заменяют дедупликацию. Полные гарантии: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Разработка и проверки

```bash
python -m venv .venv
# Windows: .venv\Scripts\Activate.ps1
# Linux/macOS: source .venv/bin/activate
python -m pip install -e 'backend[dev]'
cd backend
pytest
ruff check eventrelay tests
cd ../frontend
npm install
npm run build
```

Для разработки интерфейса запустите API отдельно, затем `npm run dev` в `frontend`; Vite проксирует запросы к API на `127.0.0.1:8000`. Для отдельного worker:

```bash
python -m eventrelay.worker
```

`EVENTRELAY_EMBEDDED_WORKER` должен быть `false`, если worker запускается отдельно. Переменные окружения, общая модель данных и решения описаны в [документации архитектуры](docs/ARCHITECTURE.md). GitHub Actions проверяет Python, сборку интерфейса и интеграцию с PostgreSQL / RabbitMQ.

Фактически выполненные проверки текущей сборки и границы проверки окружения: [docs/VERIFICATION.md](docs/VERIFICATION.md).

## Нагрузочный замер

Создайте отдельный проект, при необходимости — получателя, затем запустите из корня:

```bash
python scripts/benchmark.py --project-id PROJECT_ID --count 1000 --concurrency 20 --output artifacts/benchmark.json
```

Скрипт читает token из `EVENTRELAY_ADMIN_TOKEN` или ключ из `EVENTRELAY_API_KEY`. Он измеряет **приём событий API**, а не полную доставку. В отчёте — окружение клиента, число принятых событий, HTTP-ошибки, пропускная способность, p50/p95/p99 задержки запросов. Для сравнения сохраните также характеристики сервера, транспорт, число worker и конфигурацию получателей. Готовых утверждений о RPS проект не содержит: их нужно подтвердить на своём стенде.

## Границы первой версии

- Гарантии допускают повторную доставку. Число попыток ограничено; недоступный получатель приводит к явному `dead`, а не бесконечному ожиданию. Порядок событий не гарантируется.
- SQLite — локальный режим; распределённую конкуренцию и поведение брокера проверяйте на PostgreSQL + RabbitMQ.
- Admin token даёт полный доступ. Это рабочая консоль одного оператора, без SSO, ролей и самостоятельной регистрации организаций.
- Схема создаётся при старте. Для эволюции существующей production-БД нужны миграции; автоматического обновления схемы нет.
- Нет автоматической политики очистки истории, ротации секретов, HA-кластера и гарантий восстановления после потери диска. Нужны резервное копирование, лимиты хранения и эксплуатационная настройка.
- Проверка URL запрещает приватные адреса по умолчанию, но не обеспечивает DNS pinning. Для недоверенных пользователей обязательна сетевая фильтрация исходящего трафика. Деморежим с приватными URL запускайте только локально.

Технические решения и компромиссы: [docs/ADR.md](docs/ADR.md).
