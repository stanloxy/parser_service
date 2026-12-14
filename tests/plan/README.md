# Проверки Parser Service по учебному плану

| Сценарии | Реализация |
| --- | --- |
| Б01–Б07, Б10, Б12, Б14 | [test_unit.py](test_unit.py) и проверки расчёта статуса в [test_worker_processor.py](../test_worker_processor.py) |
| Б08, Б09, Б15 | [test_job_service.py](../test_job_service.py) |
| Б13 | [test_worker_processor.py](../test_worker_processor.py) |
| Б11, И01–И10 | [test_integration.py](test_integration.py). Расширенные проверки блокировок находятся в [test_worker_concurrency.py](../test_worker_concurrency.py) |
| А01–А07 | [test_acceptance.py](test_acceptance.py), HTTP к отдельному Uvicorn |
| Н01–Н12 | [load.py](load.py) и [load.js](load.js) |

## Блочные тесты

Выполняйте команды из корня репозитория.

```sh
uv sync --locked
uv run pytest -q
```

Проверки с PostgreSQL и Redis автоматически пропускаются, пока стенд не настроен. Все подмены используют фиктивную сессию Instagram.

## Интеграционные и аттестационные тесты

Нужны Python 3.12, Docker Compose и свободные локальные порты 55432 и 56379. Compose запускает выделенные PostgreSQL 17 и Redis 7. Pytest управляет отдельными процессами Uvicorn и Celery prefork. Они наследуют общие библиотечные двойники, проверяют исходящие подключения Python и разрешают соединения только с loopback. Стенд очищает три таблицы и Redis DB 15 перед каждым случаем. Запускайте только один прогон на этом стенде.

```sh
docker compose -f tests/plan/compose.yaml up -d --wait
export PARSER_PLAN_DATABASE_URL='postgresql+asyncpg://parser:fixture-only@127.0.0.1:55432/parser_test?ssl=disable'
export PARSER_PLAN_REDIS_URL='redis://127.0.0.1:56379/15'
export TEST_DATABASE_URL="$PARSER_PLAN_DATABASE_URL"
export PARSER_PLAN_STOP_DEPS='docker compose -f tests/plan/compose.yaml stop postgres redis'
export PARSER_PLAN_START_DEPS='docker compose -f tests/plan/compose.yaml up -d --wait postgres redis'

export PARSER_PLAN_ARTIFACTS="$(mktemp -d)"
DATABASE_URL="$PARSER_PLAN_DATABASE_URL" REDIS_URL="$PARSER_PLAN_REDIS_URL" \
  INSTAGRAM_SESSION_ID=test-session uv run alembic upgrade head
uv run pytest -q --junitxml="$PARSER_PLAN_ARTIFACTS/pytest.xml"
```

JUnit, HTTP-трассы, события входа в библиотечные двойники, SQL-снимки, снимки очереди и журналы API/Celery лежат в каталоге `PARSER_PLAN_ARTIFACTS`. Для А07 команды остановки и восстановления должны управлять обоими выделенными сервисами. Окна наблюдения И06 и И07.1 составляют 60 секунд каждое. `PARSER_PLAN_OBSERVE_SECONDS` можно задать для короткой проверки стенда.

## Нагрузочные профили

Установите k6 и запустите команды с теми же переменными стенда. `minimum` включает Н01, все ступени Н02, Н03 и Н08, а также Н04. Аргумент `all` включает дополнительные профили. Н06 запускается только при наличии подходящей ступени по трём полным прогонам Н02 в каталоге результатов.

```sh
export PARSER_PLAN_DOCKER_STATS='docker stats --no-stream --format "{{json .}}" parser-verification-postgres-1 parser-verification-redis-1'
uv run python -m tests.plan.load minimum --output "$(mktemp -d)"
uv run python -m tests.plan.load N01 N08.4 --repeat 1 --smoke-seconds 5 --output "$(mktemp -d)"
```

Короткий режим сокращает измерительные окна и задержки двойников. В полном режиме используется расписание плана. Для Н04 контролируется фиксированное число пакетов, поэтому сокращённый режим сохраняет их объём. В одном подкаталоге на профиль и повтор сохраняются сырые метрики k6, HTTP-запросы с UUID, отдельный трафик сборщика, ряды Redis/Celery/PostgreSQL, ресурсы, SQL-сверка по элементам и сводные процентили. `summary.json` содержит измерения каждого повтора. `integrity.json` содержит расхождения и идентификаторы для разбора.

По окончании можно остановить стенд.

```sh
docker compose -f tests/plan/compose.yaml down
```
