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

## 🚀 Быстрый старт

Проект использует пакетный менеджер **`uv`**:

```bash
# Установка зависимостей
uv sync

# Настройка окружения
cp .env.example .env  # Укажите свои DATABASE_URL и INSTAGRAM_SESSION_ID

# Запуск базы данных в Docker
docker compose up -d postgres

# Применение миграций Alembic
uv run alembic upgrade head

# Запуск API сервера
uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Проверка работоспособности:
* Swagger UI: `http://localhost:8000/docs`
* Healthcheck: `GET http://localhost:8000/health`
