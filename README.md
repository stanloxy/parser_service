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
