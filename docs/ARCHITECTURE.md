# Архитектура Parser Service

Этот документ содержит полное архитектурное описание сервиса `parser_service`: текущее состояние, доменные модели, технические решения и целевую схему фоновой обработки.

---

## 1. Назначение сервиса и контекст системы

`parser_service` — это специализированный backend-микросервис, предназначенный исключительно для извлечения текущих публичных метрик постов/видео из социальных сетей.

### Границы ответственности (Bounded Context)

```
┌────────────────────────────────────────────────────────┐
│                   analytics_pipeline                   │
│                                                        │
│  • Проекты, клиенты, модули                            │
│  • Бизнес-метрики и отчёты                             │
│  • График замеров (24h / 72h / 7d checkpoints)         │
│  • Telegram-оповещения                                 │
└───────────────────────────┬────────────────────────────┘
                            │ HTTPS / API
                            │ (POST /v1/jobs, GET /v1/jobs/{id})
                            ▼
┌────────────────────────────────────────────────────────┐
│                     parser_service                     │
│                                                        │
│  • Прием ссылок (YouTube, Instagram, TikTok, VK, OK)   │
│  • Оркестрация очередей и выполнения парсинга          │
│  • Нормализация сырых данных в ParseResult             │
│  • Хранение истории замеров и статусов заданий         │
└───────────────────────────┬────────────────────────────┘
                            │ Network / Scraping
                            ▼
      YouTube Shorts / Instagram Reels / TikTok / VK
```

### Принцип изоляции
`parser_service` **ничего не знает** о бизнес-контексте:
* Он не знает, к какому клиенту или проекту относится ссылка.
* Он не знает, является ли замер первичным или чекпоинтом спустя 7 дней.
* Повторный замер той же ссылки создаётся как новый `JobItem` внутри нового `Job` и порождает отдельный `ParseResultModel` с отметкой времени `observed_at`.

---

## 2. Архитектурные слои сервиса (Layered Architecture)

Кодовая база сервиса строго разделена на слои ответственности:

```
                  ┌──────────────────────────────┐
                  │      HTTP API Layer          │  app/api/
                  │  (FastAPI Routers, Handlers) │
                  └──────────────┬───────────────┘
                                 │
                  ┌──────────────▼───────────────┐
                  │       Service Layer          │  app/services/
                  │   (JobService, ParseService) │
                  └──────┬───────────────┬───────┘
                         │               │
        ┌────────────────▼───┐       ┌───▼──────────────────────────┐
        │ Domain / Parsers   │       │ Persistence: Unit of Work    │  app/db/uow.py
        │ (YouTube, Insta, ..│       │ (SQLAlchemyUnitOfWork)       │
        │ app/parsers/       │       └──────────────┬───────────────┘
        └────────────────────┘                      │
                                     ┌──────────────▼───────────────┐
                                     │     Repository Layer         │  app/repositories/
                                     │ (Job, JobItem, ParseResult)  │
                                     └──────────────┬───────────────┘
                                                    │
                                     ┌──────────────▼───────────────┐
                                     │     PostgreSQL 17 Database   │  app/db/models/
                                     └──────────────────────────────┘
```

### 1. HTTP API Layer (`app/api/`)
* Тонкие контроллеры без бизнес-логики.
* Валидация входных данных через Pydantic v2 схемы (`app/schemas/`).
* Внедрение зависимостей через `Depends` (`app/api/dependencies/services.py`).
* Централизованная обработка доменных исключений в HTTP-ответы (`app/api/exception_handlers.py`).

### 2. Service Layer (`app/services/`)
* Содержит сценарии использования (Use Cases).
* `JobService`: управляет созданием пакета задач и запросом их статуса через абстрактный Unit of Work. Не зависит от деталей FastAPI и SQLAlchemy.
* `ParseService`: детектирует платформу по URL, валидирует соответствие и вызывает конкретный парсер.

### 3. Domain / Parsers Layer (`app/parsers/`, `app/core/`)
* `BaseParser`: абстрактный базовый класс со строгим синхронным методом `parse(url: str) -> ParseResult`.
* `get_parser(platform)`: фабрика (Registry) получения нужной реализации парсера.
* `platform_detector.py`: детекция платформы по хосту URL (`youtube.com`, `youtu.be`, `instagram.com`, `tiktok.com`, `vk.com`, `ok.ru`).

### 4. Persistence Layer (`app/db/`, `app/repositories/`)
* **Repository Pattern:** инкапсулирует запросы к БД (`get_by_id`, `add`, `get_by_job_id`). Репозитории вызывают только `session.flush()`, но **никогда не вызывают `commit()`**.
* **Unit of Work Pattern (`SQLAlchemyUnitOfWork`):** определяет границы транзакции (`async with uow:`). На каждый вход создаётся изолированная сессия `AsyncSession`. При выходе без ошибок автоматически выполняется `commit()`, при возникновении ошибки — `rollback()`.

---

## 3. Обоснование синхронности парсеров

> [!IMPORTANT]
> **Парсеры намеренно реализованы как СИНХРОННЫЕ (`def parse(self, url)`).**

### Почему:
1. Используемые библиотеки (`yt-dlp`, `instagrapi`) являются **синхронными и блокирующими I/O**.
2. В экосистеме Python попытки обернуть блокирующий сетевой парсер в псевдо-асинхронный `async def` создают иллюзию асинхронности, но на самом деле блокируют Event Loop сервера при высокой нагрузке.
3. **Асинхронность архитектуры достигается на уровне процессов и очередей задач (Background Workers / Celery)**, где синхронный вызов парсера изолирован в отдельном процессе воркера и не мешает HTTP API отвечать клиентам за миллисекунды.

---

## 4. Модели данных (PostgreSQL)

База данных является **единственным надежным источником правды (Durable Source of Truth)**.

```mermaid
erDiagram
    jobs ||--o{ job_items : "has (1:N)"
    job_items ||--o| parse_results : "produces (1:0..1)"

    jobs {
        uuid id PK
        job_status status
        int total_items
        timestamptz created_at
        timestamptz started_at
        timestamptz finished_at
    }

    job_items {
        uuid id PK
        uuid job_id FK
        text url
        platform platform
        job_item_status status
        int attempts
        varchar error_type
        text error_message
        timestamptz created_at
        timestamptz started_at
        timestamptz finished_at
    }

    parse_results {
        uuid id PK
        uuid job_item_id FK "UNIQUE"
        text canonical_url
        varchar platform_post_id
        text title
        varchar author
        timestamptz published_at
        int views
        int likes
        int comments
        int reposts
        timestamptz observed_at
    }
```

### Особенности схемы:
* **UUID Primary Keys:** Все таблицы наследуют `UUIDMixin` с первичным ключом `UUID` (`uuid4`).
* **PostgreSQL Enums:** Перечисления `job_status`, `job_item_status`, `platform` настроены с `values_callable`, чтобы в PostgreSQL сохранялись строковые значения (`queued`, `youtube`), а не имена Python enum (`QUEUED`, `YOUTUBE`).
* **Каскадное удаление:** `job_items` и `parse_results` имеют `ON DELETE CASCADE` по внешним ключам.
* **Индексы:** `job_items.job_id` проиндексирован для быстрого чтения пачки элементов задачи.
* **Связь 1:1 между JobItem и ParseResult:** `parse_results.job_item_id` уникален (`UNIQUE`). Повторный замер публикации создаётся через новый `JobItem`, а не перезапись результата.

---

## 5. Целевая схема обработки: Celery + Redis

В текущем состоянии HTTP API создает записи `Job` и `JobItem` со статусом `queued`.  
Целевая инфраструктура добавляет **Redis (брокер очередей)** и **Celery Workers (пул процессов парсинга)**.

```mermaid
sequenceDiagram
    autonumber
    actor Client as analytics_pipeline
    participant API as FastAPI (HTTP API)
    participant DB as PostgreSQL (Durable DB)
    participant Queue as Redis (Broker)
    participant Worker as Celery Worker
    participant Ext as Social Media (YT/IG/TT)

    Client->>API: POST /v1/jobs (urls list)
    activate API
    API->>DB: INSERT Job (QUEUED) & JobItems (QUEUED)
    DB-->>API: Transaction Committed
    API->>Queue: Enqueue item IDs (task: process_job_item)
    API-->>Client: HTTP 202 Accepted {id: job_id, status: queued}
    deactivate API

    Queue->>Worker: Dispatch task(job_item_id)
    activate Worker
    Worker->>DB: UPDATE JobItem status = RUNNING, attempts += 1
    Worker->>Ext: parser.parse(url) [Synchronous I/O]
    Ext-->>Worker: Raw Metrics Data
    Worker->>DB: INSERT ParseResultModel & UPDATE JobItem (COMPLETED)
    Worker->>DB: Recalculate & UPDATE Job status (if all items finished)
    deactivate Worker

    Client->>API: GET /v1/jobs/{job_id}
    API->>DB: SELECT Job with JobItems & ParseResults
    API-->>Client: HTTP 200 OK {status: completed, items: [...]}
```

### Ключевые принципы интеграции с очередями:

1. **DB Commit ДО Enqueue (Предотвращение гонки):**
   * Задача в очередь Redis отправляется **только после успешного завершения транзакции в PostgreSQL** (`uow.commit()`).
   * Воркер не должен получить задачу до того, как транзакция зафиксирована в БД (иначе воркер получит `RecordNotFound`).

2. **Передача только ID (Lightweight Payload):**
   * В Celery передается только `job_item_id: str(UUID)`.
   * Никакие тяжелые ORM-объекты или сущности сессии не сериализуются в очередь.

3. **Изолированная транзакция воркера:**
   * Воркер открывает свой собственный контекст `SQLAlchemyUnitOfWork`.
   * Переводит `JobItem.status` в `running`, фиксирует коммит.
   * Выполняет парсинг.
   * При успехе: сохраняет `ParseResultModel`, меняет статус `JobItem` на `completed`.
   * При ошибке: сохраняет `error_type`, `error_message`, меняет статус на `failed` (или планирует retry, если ошибка временная).

4. **Конечный автомат статусов задачи (Job State Machine):**
   * Статус `Job.status` вычисляется по состояниям его дочерних элементов:
     * Если все элементы `queued` → `queued`
     * Если хотя бы один элемент `running` → `running`
     * Если все элементы `completed` → `completed`
     * Если часть `completed`, а часть `failed` → `partial`
     * Если все элементы `failed` → `failed`

5. **Стратегии получения результатов клиентом (Pull vs Push):**
   * **Pull-модель (Adaptive Polling через `GET /v1/jobs/{id}`):**
     * Клиент периодически опрашивает статус джобы.
     * *Преимущество инкрементальности:* клиент видит прогресс в реальном времени и может забирать уже спарсенные ссылки (`completed` с `result`), не дожидаясь окончания всей пачки.
     * *Адаптивные интервалы (Backoff):* для больших пакетов (50–100 ссылок) клиент делает паузу перед первой проверкой (30–40 секунд), сводя общее число запросов к 2–4 на всю джобу.
   * **Push-модель (Webhooks — Phase 5):**
     * Для исключения необходимости опрашивать сервер при обработке больших пакетов клиент может передать опциональный `webhook_url` в `POST /v1/jobs`.
     * Воркер в момент перехода `Job` в финальный статус (`COMPLETED`, `PARTIAL`, `FAILED`) отправляет HTTP POST запрос с полным телом `JobRead` на указанный URL.
     * Количество GET-запросов со стороны клиента: 0.

---

## 6. Специфика платформ и устойчивость

### Instagram
* Используется библиотека `instagrapi`.
* Авторизация осуществляется по `session_id` (хранится в защищенном `.env`).
* Для Reels используется поле `media.play_count` (поле `view_count` часто возвращает `None`).
* **Эволюция:** в будущем необходим `SessionProvider` с пулом сессий/аккаунтов. Если Instagram выставляет Checkpoint/2FA, воркер не должен запрашивать ввод интерактивно, а помечает сессию флагом `needs_reauth`.

### YouTube Shorts & TikTok
* Используется библиотека `yt-dlp`.
* Параметры экстракции: `quiet: True`, `skip_download: True`.
* Получаемые метрики: `view_count`, `like_count`, `comment_count`, `repost_count`.

### Управление прокси (ProxyProvider)
* Нагрузка на соцсети требует ротации прокси.
* Прокси не передаются клиентом через API, а управляются внутренней инфраструктурой воркеров (пулы прокси с проверкой healthcheck и cooldown при получении HTTP 429).

---

## 7. Развертывание и инфраструктура

* **Контейнеризация:** `Dockerfile` на базе `python:3.12-slim` с использованием быстрого бинарного файла `uv`.
* **Оркестрация контейнеров:** `docker-compose.yaml`:
  * `api` — сервис FastAPI (порт 8000).
  * `postgres` — PostgreSQL 17 с настроенным `healthcheck` (`pg_isready`).
  * `redis` — брокер задач Celery (будет добавлен на этапе очередей).
  * `worker` — процесс Celery worker (будет добавлен на этапе очередей).
* **Постоянство данных:** в продакшене данные PostgreSQL выносятся в persistent bind-mount директорию (`/srv/parser-service/postgres/data`).
* **Сетевая безопасность:** Порт PostgreSQL не публикуется в открытый интернет; доступ к API защищается через Nginx (HTTPS) и API Key аутентификацию.


## 8. Конкурентное обновление статусов Job

В обеих транзакциях `JobItemProcessor.process()` родительская запись `Job`
получается через `JobRepository.get_by_id_for_update()` (`SELECT ... FOR UPDATE`)
до изменения полей `JobItem`. Блокировка удерживается до commit или rollback UoW.
Сохранение результата элемента и пересчёт статуса Job выполняются в одной
транзакции. Синхронный парсинг выполняется между транзакциями без блокировки.

Это сериализует обновления одной Job: последний завершающий воркер видит
зафиксированные результаты предыдущих. Без блокировки два последних воркера
могут видеть чужой элемент ещё `running` и оставить Job в `running`, даже если
после обоих commit все элементы завершены.

`tests/test_worker_concurrency.py` проверяет реальные блокировки PostgreSQL,
конкурентный старт и завершение, сочетания успеха/ошибки, наличие оставшихся
`queued`/`running`, освобождение блокировки при commit/rollback и независимость
разных Job. Контрольные тесты без блокировки воспроизводят исходную гонку.

### Структура процессора

`process()` координирует три этапа: `_start_item()` → `_parse_item()` →
`_finish_item()`. Старт и завершение используют отдельные UoW, а синхронный
парсинг выполняется между ними. `_start_item()` возвращает неизменяемый
`ParseContext` с URL и платформой вместо ORM-объекта из закрытой сессии.
Отсутствующий элемент останавливает обработку до вызова парсера.

`_finish_item()` принимает ровно один исход: `result` либо `error`.
Создание ORM-результата вынесено в `_build_parse_result()`, а пересчёт Job —
в `_refresh_job_status()`, который использует уже открытый UoW с блокировкой
родительской записи. Ошибки БД не перехватываются как ошибки парсинга.

Защита от повторной обработки одного JobItem и восстановление после аварийного
завершения воркера остаются отдельными задачами; блокировка Job сама по себе
не реализует эти механизмы.
