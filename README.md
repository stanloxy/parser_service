# Parser Service

Высокопроизводительный сервис на базе Python 3.12, FastAPI, PostgreSQL и Celery для извлечения актуальных метрик контента (просмотры, лайки, комментарии, репосты) из социальных сетей (YouTube, Instagram, TikTok, VK, OK).

Сервис спроектирован как изолированный компонент, выделенный из контура `analytics_pipeline`.

---

## 📚 Документация проекта

Вся архитектура, правила и дорожная карта структурированы в директории `docs/`:

* 🤖 **[AGENTS.md](AGENTS.md)** — Главный контракт взаимодействия AI-агентов (Оркестратор + Codex), процесс передачи задач и Definition of Done.
* 🏛️ **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** — Подробное архитектурное описание: слоистая модель, Unit of Work, схема БД, целевая схема очередей Celery + Redis, специфика парсеров.
* 📜 **[docs/RULES.md](docs/RULES.md)** — 20 фундаментальных архитектурных правил, стандарты кода, соглашения по именованию, безопасность секретов и правила тестирования.
* 📋 **[docs/TASKS.md](docs/TASKS.md)** — Актуальный бэклог задач и дорожная карта (Roadmap) с чек-листами готовности.
* 💡 **[docs/SKILLS_GUIDE.md](docs/SKILLS_GUIDE.md)** — Руководство по эффективному использованию Skills (Навыков) для агентов и шаблоны передачи задач для Codex.

---

## 🚀 Быстрый старт (Docker Compose)

Основной способ развертывания всех компонентов сервиса (API, PostgreSQL, далее Redis и Celery воркер) — **Docker Compose**.

### 1. Подготовка окружения
Создайте файл `.env` на основе шаблона и укажите ваш `INSTAGRAM_SESSION_ID`:
```bash
cp .env.example .env
```

### 2. Сборка и запуск контейнеров
Запустите сервисы (PostgreSQL и FastAPI API) в фоновом режиме:
```bash
docker compose up -d --build
```

### 3. Применение миграций базы данных
Примените миграции Alembic внутри работающего контейнера API:
```bash
docker compose exec api uv run alembic upgrade head
```

### 4. Проверка работоспособности
* **Swagger UI / OpenAPI docs:** [http://localhost:8000/docs](http://localhost:8000/docs)
* **Healthcheck:** `curl http://localhost:8000/health`
* **Просмотр логов API:** `docker compose logs -f api`
* **Остановка контейнеров:** `docker compose down`

---

## 💻 Локальная разработка без Docker (опционально)

Если требуется запускать сервер или тесты локально на хост-машине через пакетный менеджер **`uv`**:

```bash
# 1. Запуск только базы данных в Docker (порт 5432 проброшен на хост)
docker compose up -d postgres

# 2. Установка зависимостей
uv sync

# 3. Применение миграций локально
uv run alembic upgrade head

# 4. Запуск dev-сервера с hot-reload
uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```


## Тестирование конкурентных воркеров

Обычный запуск: `uv run pytest -q`. Парсеры мокируются, обращения к соцсетям нет.

Для реальных тестов блокировок PostgreSQL укажите `TEST_DATABASE_URL`: имя
отдельной тестовой БД должно заканчиваться на `_test`. Подготовьте эту БД
существующими миграциями, затем запустите тесты:

```bash
export TEST_DATABASE_URL='postgresql+asyncpg://test_user:test_password@127.0.0.1:5432/parser_service_test'
DATABASE_URL="$TEST_DATABASE_URL" uv run alembic upgrade head
DATABASE_URL="$TEST_DATABASE_URL" uv run pytest -q
```

Остальные настройки (`INSTAGRAM_SESSION_ID`, `REDIS_URL`) должны быть заданы
через окружение или `.env`; в тестах можно использовать заглушки. Redis для
этих тестов не требуется. Без `TEST_DATABASE_URL` PostgreSQL-тесты пропускаются.
Фикстуры удаляют созданные ими Job вместе с дочерними элементами и результатами.
