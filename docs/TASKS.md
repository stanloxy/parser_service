# Дорожная карта и бэклог задач (TASKS.md)

Этот документ содержит актуальный список задач по проекту `parser_service`.  
Каждая задача имеет четкий критерий готовности (**Definition of Done**) и предназначена для выполнения исполнителем (**Codex**) под контролем оркестратора (**Antigravity**).

---

## Сводный статус реализации

* [x] **Phase 0: Git & GitHub:** Инициализация GitHub репозитория, чистка секретов и послойная фиксация коммитов.
* [x] **Парсеры платформ:** YouTube (`yt-dlp`), TikTok (`yt-dlp`), Instagram (`instagrapi`).
* [x] **Нормализация данных:** Схема `ParseResult` со строгой типизацией метрик (`views`, `likes`, `comments`, `reposts`).
* [x] **База данных:** PostgreSQL 17, SQLAlchemy 2.0 async, UUIDMixin, Enum mapping через `values_callable`.
* [x] **Миграции:** Alembic настроен, начальная миграция `da18a0e80c35_initial_schema` создана и применена.
* [x] **Паттерны доступа к данным:** Repository Pattern + Unit of Work (`SQLAlchemyUnitOfWork`).
* [x] **Сервисный слой:** `JobService.create_job()`, `JobService.get_job()`, `ParseService`.
* [x] **API Endpoints:** `POST /v1/jobs` (HTTP 202 Accepted + JobCreated), `GET /v1/jobs/{job_id}` (объявлен роут).
* [x] **Обработка 404 для GET Job:** Регистрация `JobNotFoundError` в exception handlers.
* [x] **Автоматические тесты:** Настройка pytest и тесты для эндпоинтов `/v1/jobs`.
* [x] **Очереди задач:** Redis + Celery инфраструктура.
* [x] **Фоновый воркер:** Асинхронное выполнение `process_job_item(job_item_id)` и расчет статусов.
* [x] **Выдача результатов:** Включение `ParseResult` в схему ответа `JobRead`.

---

## 🚀 Phase 0: Инициализация GitHub и послойные коммиты (ПЕРВАЯ ЗАДАЧА)

### [x] Task 0.1: Гигиена секретов и настройка `.gitignore`
* **Статус:** Выполнено ✅
* **Приоритет:** Блокирующий (Critical)
* **Контекст:** В репозитории не должно быть реальных токенов. В `test.py` сейчас захардкожен реальный Instagram Session ID, а `.gitignore` не закрывает `__pycache__` в подкаталогах.
* **Что сделать:**
  1. Удалить или очистить `test.py` от захардкоженного `SESSION_ID` (заменить на заглушку или удалить файл, так как тесты будут перенесены в `tests/`).
  2. Удалить мертвый код: `app/db/transaction.py`, `app/db/sqlalchemy_transaction.py`, корневой пустой `main.py`.
  3. Создать `.env.example` с шаблонными значениями (`DATABASE_URL`, `INSTAGRAM_SESSION_ID=your_session_id_here`).
  4. Обновить `.gitignore`, включив:
     ```gitignore
     .env
     .venv/
     **/__pycache__/
     *.py[cod]
     .pytest_cache/
     .ruff_cache/
     .DS_Store
     ```
* **Definition of Done:**
  - `git status` не показывает секретов и мусорных файлов компилятора.

---

### [x] Task 0.2: Послойные коммиты существующей кодовой базы (Layered Commits)
* **Статус:** Выполнено ✅
* **Приоритет:** Блокирующий (Critical)
* **Контекст:** Заливать весь проект одним гигантским коммитом запрещено. Код должен быть закоммичен послойно, отражая архитектурные слои.
* **Порядок коммитов:**
  1. **Коммит 1 (Инфраструктура и документация):**
     * Файлы: `.gitignore`, `.dockerignore`, `.python-version`, `pyproject.toml`, `uv.lock`, `Dockerfile`, `docker-compose.yaml`, `.env.example`, `README.md`, `AGENTS.md`, `docs/*`.
     * Сообщение: `build: инициализация проекта, окружение uv, docker и архитектурная документация`
  2. **Коммит 2 (Ядро и схемы данных):**
     * Файлы: `app/__init__.py`, `app/core/`, `app/schemas/`.
     * Сообщение: `feat(core): перечисления Platform/JobStatus, конфиг, детекция ссылок и Pydantic схемы`
  3. **Коммит 3 (База данных и миграции):**
     * Файлы: `app/db/__init__.py`, `app/db/base.py`, `app/db/mixins.py`, `app/db/models/`, `app/db/session.py`, `alembic/`, `alembic.ini`.
     * Сообщение: `feat(db): модели SQLAlchemy (Job, JobItem, ParseResult) и миграции Alembic`
  4. **Коммит 4 (Репозитории и Unit of Work):**
     * Файлы: `app/repositories/`, `app/db/uow.py`.
     * Сообщение: `feat(repositories): Generic Repository, специализированные репозитории и Unit of Work`
  5. **Коммит 5 (Парсеры платформ):**
     * Файлы: `app/parsers/`.
     * Сообщение: `feat(parsers): синхронные парсеры YouTube, TikTok, Instagram и Registry`
  6. **Коммит 6 (Сервисный слой):**
     * Файлы: `app/services/`.
     * Сообщение: `feat(services): сервисный слой JobService (UoW) и ParseService`
  7. **Коммит 7 (HTTP API и FastAPI приложение):**
     * Файлы: `app/api/`, `app/main.py`.
     * Сообщение: `feat(api): FastAPI приложение, роутеры /v1/jobs и /v1/parse, DI и exception handlers`
* **Definition of Done:**
  - История `git log --oneline` содержит 7 четких послойных коммитов.

---

### [x] Task 0.3: Подключение к GitHub и отправка кода
* **Статус:** Выполнено ✅
* **Приоритет:** Блокирующий (Critical)
* **Что сделать:**
  1. Создать репозиторий на GitHub (например, `parser_service`).
  2. Привязать remote: `git remote add origin git@github.com:...` (или https).
  3. Отправить ветку в `main`: `git branch -M main && git push -u origin main`.
* **Definition of Done:**
  - Код и все послойные коммиты доступны в удаленном репозитории GitHub.

---

## 🎯 Phase 1: Завершение GET Job & Базовая стабилизация

### [x] Task 1.1: Обработка `JobNotFoundError` (HTTP 404)
* **Статус:** Выполнено ✅
* **Приоритет:** Блокирующий (Critical)
* **Контекст:** В `app/api/jobs.py` сервис выбрасывает `JobNotFoundError(job_id)`, но в `app/api/exception_handlers.py` и `app/main.py` хэндлер не зарегистрирован. Сейчас запрос несуществующего UUID падает с ошибкой 500.
* **Что сделать:**
  1. В `app/core/exceptions.py` убедиться, что `JobNotFoundError` наследуется от базового `ParserServiceError` (или отдельного доменного исключения).
  2. В `app/api/exception_handlers.py` добавить функцию `job_not_found_handler(request: Request, exc: JobNotFoundError) -> JSONResponse` со статусом `404` и телом:
     ```json
     {
       "error": "job_not_found",
       "message": "Job <job_id> not found"
     }
     ```
  3. В `app/main.py` зарегистрировать хэндлер через `app.add_exception_handler(JobNotFoundError, job_not_found_handler)`.
* **Definition of Done:**
  - Запрос `GET /v1/jobs/{non_existent_uuid}` возвращает HTTP 404 и ожидаемый JSON.
  - Запрос `GET /v1/jobs/invalid-uuid` возвращает HTTP 422 (валидация FastAPI).

---

### [x] Task 1.2: Очистка мертвого кода и гигиена репозитория
* **Статус:** Выполнено ✅ (в рамках Task 0.1)
* **Приоритет:** Высокий
* **Контекст:** В проекте остались неиспользуемые артефакты ранних черновиков:
  * `app/db/transaction.py` и `app/db/sqlalchemy_transaction.py` (полностью заменены на `app/db/uow.py`).
  * Корневой `main.py` (пустая заглушка от `uv init`).
  * `.gitignore` не скрывает `__pycache__` в подкаталогах и кэш инструментов.
* **Что сделать:**
  1. Удалить `app/db/transaction.py` и `app/db/sqlalchemy_transaction.py`.
  2. Удалить корневой `main.py`.
  3. Дополнить `.gitignore` правилами для Python, pytest, IDE (`.idea`, `.vscode`, `.pytest_cache`, `**/__pycache__`, `*.pyc`).
  4. Создать безопасный `.env.example` без реальных токенов.
* **Definition of Done:**
  - `git status` не показывает мусорных `.pyc` файлов.
  - Проект запускается без ошибок импорта.

---

### [x] Task 1.3: Настройка pytest и покрытие тестами эндпоинтов `/v1/jobs`
* **Статус:** Выполнено ✅
* **Приоритет:** Высокий
* **Контекст:** Папка `tests/` пуста. Необходимо заложить фундамент автоматизированного тестирования.
* **Что сделать:**
  1. Добавить в `pyproject.toml` зависимости `pytest`, `pytest-asyncio`, `httpx` (через `uv add --dev`).
  2. Настроить `tests/conftest.py`: фикстуры для FastAPI `AsyncClient` и тестового Unit of Work (in-memory mock или тестовая база).
  3. Создать `tests/test_jobs_api.py`:
     - Тест успешного создания джобы: `POST /v1/jobs` -> 202 Accepted.
     - Тест валидации входных данных: пустой список `items` -> 422.
     - Тест чтения существующей джобы: `GET /v1/jobs/{id}` -> 200 OK со списком элементов.
     - Тест чтения несуществующей джобы: `GET /v1/jobs/{random_uuid}` -> 404 Not Found.
     - Тест передачи невалидного UUID: `GET /v1/jobs/not-a-uuid` -> 422.
* **Definition of Done:**
  - Команда `uv run pytest` успешно выполняет все тесты без падений.

---

## 🚀 Phase 2: Инфраструктура очередей (Redis + Celery)

### [x] Task 2.1: Добавление Redis и зависимостей очередей
* **Статус:** Выполнено ✅
* **Приоритет:** Высокий
* **Что сделать:**
  1. Добавить в `pyproject.toml` зависимости `celery` и `redis`.
  2. В `docker-compose.yaml` добавить сервис `redis` с healthcheck.
  3. В `app/core/config.py` добавить переменную `redis_url: str`.
* **Definition of Done:**
  - `docker compose up` поднимает postgres и redis в статусе `healthy`.

---

### [x] Task 2.2: Инициализация Celery App
* **Статус:** Выполнено ✅
* **Приоритет:** Высокий
* **Что сделать:**
  1. Создать модуль `app/worker/celery_app.py`.
  2. Настроить Celery экземпляр: broker URL из настроек, сериализатор `json`, таймзону UTC.
  3. Добавить сервис `worker` в `docker-compose.yaml` с командой запуска `uv run celery -A app.worker.celery_app worker --loglevel=info`.
* **Definition of Done:**
  - Контейнер воркера успешно стартует и подключается к Redis.

---

## ⚙️ Phase 3: Фоновая обработка задач (Worker & Job Processing)

### [x] Task 3.1: Реализация Celery Task `process_job_item`
* **Статус:** Выполнено ✅
* **Приоритет:** Высокий
* **Контекст:** Воркер должен принимать только `job_item_id: str`.
* **Что сделать:**
  1. Создать задачу Celery `process_job_item(job_item_id: str)`.
  2. Внутри задачи:
     - Создать изолированный `SQLAlchemyUnitOfWork`.
     - Загрузить `JobItem`.
     - Перевести статус в `RUNNING`, увеличить `attempts += 1`, зафиксировать коммит.
     - Вызвать синхронный `ParseService.parse(item.url, item.platform)`.
     - При успехе: сохранить `ParseResultModel`, перевести статус `JobItem` в `COMPLETED`, записать `finished_at`.
     - При ошибке (`ParsingError`, `MetricUnavailableError`): сохранить `error_type`, `error_message`, перевести статус в `FAILED`, записать `finished_at`.
* **Definition of Done:**
  - Воркер успешно обрабатывает отдельный `job_item_id`, данные сохраняются в PostgreSQL.

---

### [x] Task 3.2: Агрегация статуса Job (State Machine)
* **Статус:** Выполнено ✅
* **Приоритет:** Средний
* **Что сделать:**
  1. После завершения каждого `job_item` проверять состояние всех элементов родительского `Job`.
  2. Обновлять `Job.status`:
     - Все `completed` → `JobStatus.COMPLETED`
     - Все `failed` → `JobStatus.FAILED`
     - Смешанные → `JobStatus.PARTIAL`
  3. Проставлять `started_at` (при старте первого элемента) и `finished_at` (когда все элементы завершены).
* **Definition of Done:**
  - При завершении всех элементов джоба автоматически переходит в финальный статус.

---

### [x] Task 3.3: Постановка задач в очередь из `JobService.create_job`
* **Статус:** Выполнено ✅
* **Приоритет:** Высокий
* **Контекст:** Отправлять задачи в Celery нужно **строго после фиксации транзакции в БД**.
* **Что сделать:**
  1. В `JobService.create_job()` после выхода из блока `async with uow:` отправить для каждого созданного `job_item.id` таску в Celery:
     ```python
     for item_id in created_item_ids:
         process_job_item.delay(str(item_id))
     ```
* **Definition of Done:**
  - При отправке `POST /v1/jobs` задачи автоматически подхватываются воркером и переходят из `queued` в `running` и далее `completed`.

---

## 📊 Phase 4: Отдача результатов парсинга через API

### [x] Task 4.1: Включение `ParseResult` в схему `JobItemRead` (отдача в JobRead)
* **Статус:** Выполнено ✅
* **Приоритет:** Средний
* **Контекст:** Клиенту нужны не только статусы выполнения, но и сами собранные метрики.
* **Что сделать:**
  1. В схему `JobItemRead` (`app/schemas/job.py`) добавить поле `result: ParseResult | None = None`.
  2. В `JobItemRepository` добавить метод загрузки элементов вместе со связанными `ParseResultModel` (через `joinedload` или `selectinload`).
  3. В `JobService.get_job()` маппить полученный `ParseResultModel` в схему ответа.
* **Definition of Done:**
  - Запрос `GET /v1/jobs/{id}` для завершенной джобы возвращает `views`, `likes`, `comments`, `reposts`, `canonical_url` для каждого элемента.

### [x] Task 4.2: Сквозное тестирование на боевом сервере (End-to-End Smoke Test)
* **Статус:** Выполнено ✅
* **Приоритет:** Высокий
* **Контекст:** Проверка устойчивости микросервиса в Docker под реальной нагрузкой на сервере `analytics-prod` с пакетом из 297 ссылок (99 YouTube, 99 Instagram, 99 TikTok).
* **Результаты боевого прогона:**
  - 284 ссылки (95.6%) успешно спарсены со статусом `COMPLETED` с сохранением всех метрик (`views`, `likes`, `comments`, `reposts`, `author`, `title`).
  - 13 ссылок корректно изолированы и помечены как `FAILED` (Instagram checkpoint / private media) без сбоев очередей.
  - State Machine корректно зафиксировал статус задачи `PARTIAL` и проставил `finished_at`.
  - Устранен `asyncpg.InterfaceError` через изоляцию соединений с `NullPool` и хуком `worker_process_init`.
* **Definition of Done:**
  - Сервис стабильно выдерживает параллельную обработку 300+ ссылок на 4 worker-процессах.

---

## 🔌 Phase 5: Интеграция с `analytics_pipeline`

### Task 5.1: Аутентификация сервиса (API Key)
* **Приоритет:** Средний
* **Что сделать:**
  1. Добавить заголовок безопасности `X-API-Key`.
  2. Добавить middleware/dependency для проверки ключа при запросах от `analytics_pipeline`.
* **Definition of Done:**
  - Неавторизованные запросы к эндпоинтам `/v1/` отклоняются с кодом `401 Unauthorized`.

### Task 5.2: Webhook-уведомления о завершении Job (Push-модель)
* **Приоритет:** Средний
* **Контекст:** Для больших пакетов (50–100+ ссылок) клиенту неэффективно опрашивать API (polling). Клиент может передать `webhook_url` в запросе `POST /v1/jobs`.
* **Что сделать:**
  1. В схему `JobCreate` и модель `Job` добавить опциональное поле `webhook_url: HttpUrl | None = None` (создать и применить миграцию Alembic).
  2. В `JobItemProcessor` при переходе `Job.status` в терминальный статус (`COMPLETED`, `PARTIAL`, `FAILED`):
     - Если `job.webhook_url` указан, ставить задачу в Celery: `send_webhook_callback.delay(str(job.id))`.
  3. Реализовать Celery-таску отправки вебхука с сериализацией `JobRead` и ретраями с экспоненциальной задержкой.
* **Definition of Done:**
  - При создании джобы с указанием `webhook_url` сервис отправляет HTTP POST запрос с полным телом `JobRead` на указанный URL в момент завершения всех элементов.

---

## 🛡️ Phase 6: Устойчивость парсеров и пулы сессий

### Task 6.1: Instagram SessionProvider
* **Приоритет:** Позже (по мере роста нагрузки)
* **Что сделать:**
  1. Вынести хранение и получение сессий Instagram в отдельный провайдер `SessionProvider`.
  2. Обработка флага `needs_reauth` при получении 2FA / Checkpoint.

### Task 6.2: ProxyProvider
* **Приоритет:** Позже
* **Что сделать:**
  1. Ротация прокси для YouTube, TikTok, Instagram.
  2. Учет cooldown при получении HTTP 429.


## Регрессия: конкурентное завершение Job

### [x] Тесты блокировки родительской Job и агрегации статусов
* Обновлены моки процессора для `get_by_id_for_update()`.
* Проверены все 16 пар статусов JobItem и порядок блокировки до изменений.
* Добавлены тесты с независимыми PostgreSQL-транзакциями: конкурентный старт
  и завершение для всех сочетаний успешного/неуспешного парсинга, с оставшимися
  queued/running элементами и без них.
* Проверены commit/rollback, отсутствие блокировки другой Job и воспроизведение
  исходного зависания без блокировок (контрольный сценарий).
* Проверка: `uv run pytest -q` с `TEST_DATABASE_URL` на отдельной временной БД.

### [x] Декомпозиция JobItemProcessor без изменения границ транзакций
* `process()` разделён на старт, синхронный парсинг и завершение; возвращаемые
  данные для парсинга не зависят от закрытой ORM-сессии.
* Сохранены блокировки Job до изменения JobItem и атомарность сохранения
  результата с пересчётом Job.
* Исправлен ранний выход при отсутствующем элементе. Добавлены проверки
  исчезновения элемента при парсинге, отсутствующего родителя, ошибок БД
  и неоднозначного исхода завершения.
* Проверка: полный набор из 76 тестов, включая 31 сценарий PostgreSQL.

### [ ] Защита от повторного выполнения одного JobItem
* Определить разрешённые переходы состояний и правила повторных попыток.
* Проверять актуальное состояние элемента после получения блокировки Job.
* Покрыть повторную и конкурентную доставку одного item_id тестами.

### [ ] Восстановление JobItem после аварийного завершения воркера
* Определить обнаружение зависшего running и безопасное возобновление обработки.
