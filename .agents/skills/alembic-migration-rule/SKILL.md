---
name: alembic-migration-rule
description: Создавать и проверять миграции Alembic для моделей SQLAlchemy parser_service; применять при любом изменении схемы PostgreSQL.
---

# Миграции Alembic

Схема PostgreSQL изменяется только миграциями Alembic. Не используй `Base.metadata.create_all()` и не меняй структуру БД вручную. Перед началом изучи модели в `app/db/models/`, перечисления в `app/core/enums.py` и существующие миграции в `alembic/versions/`.

## Рабочий порядок

1. Измени SQLAlchemy-модель и создай ревьюируемую миграцию:

   ```bash
   uv run alembic revision --autogenerate -m "краткое_описание"
   ```

2. Вручную проверь созданный файл: автогенерация — черновик, а не доказательство корректности.
3. Примени миграцию командой `uv run alembic upgrade head`; на одноразовой или тестовой БД проверь откат через `uv run alembic downgrade -1` и повторное применение.

## Инварианты схемы

- Первичные ключи — UUID v4 через `UUIDMixin`, не целочисленные auto-increment ID.
- Для связей `Job` → `JobItem` и `JobItem` → `ParseResult` сохраняй нужные внешние ключи и `ondelete="CASCADE"`.
- PostgreSQL enum должен хранить `.value`, используя `values_callable=lambda enum: [item.value for item in enum]`; не допускай сохранения имён Python-констант.
- Учитывай существующие уникальные ограничения, индексы и связь один-к-одному `parse_results.job_item_id`.
- `upgrade()` и `downgrade()` должны быть взаимно корректны и не содержать случайных удалений таблиц, данных или индексов.

Не включай в миграцию секреты, адреса production-БД или побочные изменения, не относящиеся к модели.
