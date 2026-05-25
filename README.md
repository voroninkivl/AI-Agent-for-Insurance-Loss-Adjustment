# Insurance AI MVP v1

Локальный MVP серверной части сервиса анализа страховых случаев с ИИ-агентами.

В составе:
- FastAPI backend
- React frontend
- отдельный worker
- PostgreSQL
- Kafka
- MinIO (S3-compatible storage для prompt assets)
- Kafka UI
- три пользовательских сценария ИИ-агента:
  - `case_analysis` — структурированный анализ страхового случая
  - `document_search` — RAG-поиск по документам
  - `case_search` — RAG-поиск похожих страховых случаев по текущему кейсу
- три технических режима пайплайна:
  - `PROMPTS_ONLY`
  - `RAG_ONLY`
  - `PROMPTS_RAG`

## Что реализовано

- пользователь привязан к департаменту и списку доступных агентов
- два агента:
  - `AUTO_INSURANCE_AGENT`
  - `MEDICAL_INSURANCE_AGENT`
- prompt assets хранятся в MinIO
- question templates хранятся в PostgreSQL
- worker обрабатывает запросы асинхронно polling-ом из PostgreSQL и атомарно резервирует задания через `FOR UPDATE SKIP LOCKED`
- LLM вызывается в JSON-режиме
- LLM-провайдер выбирается через `LLM_PRIMARY_PROVIDER`: Gemini или GigaChat
- LLM-ответ валидируется по единому контракту `final_answer` + `question_results` + опциональный `case_intake`; если JSON/схема некорректны, backend делает один repair-заход с уточняющей инструкцией
- retriever включается в режимах `RAG_ONLY` и `PROMPTS_RAG`
- agent API выбирает сценарии работы:
  - `case_analysis` принимает полное описание страхового случая, проверяет границу кейса, создаёт/дополняет карточку и запускает `PROMPTS_ONLY` по умолчанию
  - `document_search` использует `RAG_ONLY` и компактный `case_context` по текущему кейсу в чате
  - `case_search` использует `RAG_ONLY` и компактный `case_context` для поиска похожих кейсов
- один чат связан только с одним страховым случаем: если новое сообщение похоже на другой кейс, backend не обновляет текущую карточку и не запускает анализ
- в LLM передаётся state-oriented `case_context`, а не полный transcript чата
- извлечённый моделью `case_intake.case_patch` применяется только через безопасный merge: пустые поля можно заполнить, конфликтующие значения не перезаписывают карточку и попадают в `conflicts`
- пользователи, департаменты, реестр страховых случаев, чаты, сообщения и текст документации хранятся в PostgreSQL
- frontend не показывает технический режим пайплайна; сценарий передаётся в контракте, а backend сам выбирает режим по умолчанию
- сохраняются:
  - request
  - run
  - использованные prompt assets
  - retrieval hits
  - raw LLM response
  - final result
  - question results
  - citations
  - lifecycle events
  - outbox events

## Быстрый запуск

### 1) Скопировать переменные окружения
Создай `.env` рядом с `docker-compose.yml` на основе `.env.example`.

Для самого первого запуска можно даже просто оставить значения по умолчанию.

### 2) Поднять контур
```bash
docker compose up --build
```

После запуска будут доступны:
- API: `http://localhost:8010`
- Web: `http://localhost:5173`
- OpenAPI docs: `http://localhost:8010/docs`
- Kafka UI: `http://localhost:8085`
- MinIO API: `http://localhost:9000`
- MinIO Console: `http://localhost:9001`

### 3) Проверить health
```bash
curl http://localhost:8010/health
```

### 4) Получить список агентов
```bash
curl http://localhost:8010/api/v1/assistants
```

### 5) Получить сценарии агента
```bash
curl http://localhost:8010/api/v1/agent/scenarios
```

### Web frontend
```bash
cd web
npm install
npm run dev
```

Локально интерфейс будет доступен на `http://localhost:5173`.

### Локальный гибридный запуск
Для разработки backend и frontend запускаются на хосте, а инфраструктура поднимается в Docker:
- PostgreSQL
- Kafka и Kafka UI
- MinIO
- Qdrant

Сначала подними инфраструктуру:

```cmd
docker compose -f docker-compose.local-infra.yml up -d --wait
```

Backend запускается локально из PyCharm или из терминала. Перед запуском установи зависимости в выбранное Python-окружение:

```cmd
cd app
python -m pip install -r requirements.txt
```

Переменные окружения для backend run configuration:

```env
DATABASE_URL=postgresql+asyncpg://app:app@127.0.0.1:5433/insurance_ai_mvp
KAFKA_BOOTSTRAP_SERVERS=127.0.0.1:9094
MINIO_ENDPOINT=http://127.0.0.1:9000
MINIO_ACCESS_KEY=minioadmin
MINIO_SECRET_KEY=minioadmin
MINIO_BUCKET=prompt-assets
MINIO_SECURE=false
UPLOAD_MAX_BYTES=10485760
JWT_SECRET_KEY=change-this-secret-in-production
JWT_ACCESS_TOKEN_EXPIRE_MINUTES=480
QDRANT_URL=http://127.0.0.1:6333
QDRANT_API_KEY=
LOCAL_ASSETS_ROOT=D:\PycharmProjects\Loss_adjustment_analyzer\app
LLM_PRIMARY_PROVIDER=gigachat
LLM_FALLBACK_PROVIDER=
LLM_PROXY_URL=http://127.0.0.1:12334
GEMINI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
GEMINI_API_KEY=<опционально, если Gemini доступен из вашей локации>
GEMINI_MODEL=gemini-2.5-flash
GIGACHAT_BASE_URL=https://gigachat.devices.sberbank.ru/api/v1
GIGACHAT_AUTH_URL=https://ngw.devices.sberbank.ru:9443/api/v2/oauth
GIGACHAT_AUTH_KEY=<твой ключ GigaChat>
GIGACHAT_SCOPE=GIGACHAT_API_PERS
GIGACHAT_MODEL=GigaChat
GIGACHAT_VERIFY_SSL=true
PROCESS_REQUESTS_INLINE=true
SEED_DATA=true
APP_ROLE=api
RAG_AUTO_INGEST=true
NO_PROXY=127.0.0.1,localhost
no_proxy=127.0.0.1,localhost
```

Команда backend из папки `app`:

```cmd
uvicorn src.main:app --reload --host 127.0.0.1 --port 8010 --env-file .env.local
```

Frontend запускается из папки `web`:

```cmd
cd web
npm install
set VITE_API_BASE_URL=http://127.0.0.1:8010
npm run dev -- --host 127.0.0.1
```

Prompt assets хранятся в MinIO, база знаний индексируется в Qdrant. Runtime-поиск по JSON-файлам не используется.
Для локального запуска в РФ удобнее использовать `LLM_PRIMARY_PROVIDER=gigachat`: Gemini может вернуть `User location is not supported for the API use`. Если нужен полностью офлайн-режим для быстрой проверки без внешней LLM, временно выставьте `LLM_PRIMARY_PROVIDER=mock`.

Qdrant-клиент в backend создаётся с `trust_env=False`, поэтому локальный Qdrant ходит напрямую и не использует системный `HTTP_PROXY`/`HTTPS_PROXY`. Proxy для внешнего LLM при этом не отключается. Если LLM должен идти через локальный proxy, задайте `LLM_PROXY_URL`, например `http://127.0.0.1:12334`.

Импорт референсных страховых случаев из JSONL в PostgreSQL и Qdrant:

```cmd
cd app
python -m src.app.tools.import_reference_cases --env-file .env.local --file knowledge_bases/insurance_cases_reference_ru.jsonl
```

Перед записью можно выполнить только валидацию:

```cmd
python -m src.app.tools.import_reference_cases --env-file .env.local --file knowledge_bases/insurance_cases_reference_ru.jsonl --dry-run
```

Скрипт загружает кейсы в `insurance_case_records`, добавляет поисковые чанки в `knowledge_document_chunks` и индексирует их в Qdrant как `doc_type=insurance_case`, чтобы сценарий `case_search` искал похожие случаи отдельно от нормативных документов.

Локальные адреса:
- Backend API: `http://127.0.0.1:8010`
- Frontend: `http://127.0.0.1:5173`
- PostgreSQL: `127.0.0.1:5433`
- Qdrant: `http://127.0.0.1:6333`
- Kafka broker для host-клиентов: `127.0.0.1:9094`
- Kafka UI: `http://127.0.0.1:8085`
- MinIO API: `http://127.0.0.1:9000`
- MinIO Console: `http://127.0.0.1:9001`

Демо-вход в web-интерфейс:
- логин: `ivan.ivanov`
- пароль: `demo`

Дополнительный демо-пользователь медицинского департамента:
- логин: `maria.medical`
- пароль: `demo`

Остановить локальную инфраструктуру:

```cmd
docker compose -f docker-compose.local-infra.yml down
```

### 6) Запустить сценарий агента
Сначала получите `access_token` демо-пользователя:
```bash
curl -X POST http://localhost:8010/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username": "ivan.ivanov", "password": "demo"}'
```

Структурированный анализ страхового случая:
```bash
curl -X POST http://localhost:8010/api/v1/agent/scenario-runs \
  -H "Authorization: Bearer <access_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "scenario": "case_analysis",
    "message": "Заявитель Иванов Иван Иванович, дата рождения 12.03.1985, телефон +7 900 111-22-33, e-mail ivanov@example.ru. ДТП произошло 14.04.2026 в Москве. Поврежден автомобиль Toyota Camry, госномер А123ВС77. ДТП оформлено европротоколом."
  }'
```

Для `case_analysis` backend создаёт или дополняет запись в `insurance_case_records`. Один чат связан только с одним страховым случаем; если продолжить тот же `chat_id`, описание будет дополнять текущую карточку.

Поиск документов:
```bash
curl -X POST http://localhost:8010/api/v1/agent/scenario-runs \
  -H "Authorization: Bearer <access_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "scenario": "document_search",
    "message": "Найди документы по европротоколу и номеру СТС/ПТС",
    "chat_id": "<chat_id из ответа case_analysis>"
  }'
```

Поиск страховых случаев:
```bash
curl -X POST http://localhost:8010/api/v1/agent/scenario-runs \
  -H "Authorization: Bearer <access_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "scenario": "case_search",
    "message": "Найди похожие ДТП с европротоколом и повреждением бампера",
    "chat_id": "<chat_id из ответа case_analysis>"
  }'
```

### 7) Создать запрос на анализ напрямую
```bash
curl -X POST http://localhost:8010/api/v1/analysis-requests \
  -H "Authorization: Bearer <access_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "assistant_code": "AUTO_INSURANCE_AGENT",
    "analysis_mode": "PROMPTS_RAG",
    "case": {
      "description": "Автомобиль получил повреждение заднего бампера на парковке. Водитель не признан виновником, но данных о схеме ДТП недостаточно."
    }
  }'
```

### 8) Получить статус
```bash
curl -H "Authorization: Bearer <access_token>" \
  http://localhost:8010/api/v1/analysis-requests/<request_id>
```

### 9) Получить результат
```bash
curl -H "Authorization: Bearer <access_token>" \
  http://localhost:8010/api/v1/analysis-results/<result_id>
```

---

## Где нужна донастройка под твою конфигурацию

### PostgreSQL
Если у тебя уже есть локальная БД или другой порт/логин, поменяй в `.env`:
- `POSTGRES_DB`
- `POSTGRES_USER`
- `POSTGRES_PASSWORD`
- `DATABASE_URL`

По умолчанию проект использует:
```env
DATABASE_URL=postgresql+asyncpg://app:app@db:5432/insurance_ai_mvp
```

Если запускаешь backend не в Docker, а локально на хосте, адрес БД нужно будет поменять, например:
```env
DATABASE_URL=postgresql+asyncpg://app:app@localhost:5432/insurance_ai_mvp
```

### Kafka
Kafka в MVP используется только для публикации финальных внешних событий.
Если нужен внешний Kafka broker, поменяй:
- `KAFKA_BOOTSTRAP_SERVERS`

Для локального docker-compose используется:
```env
KAFKA_BOOTSTRAP_SERVERS=kafka:9092
```

Если клиент будет обращаться с хоста напрямую, наружу брокер проброшен на:
```text
localhost:9094
```

### MinIO / S3
Если хочешь использовать не локальный MinIO, а внешний S3-compatible storage, поменяй:
- `MINIO_ENDPOINT`
- `MINIO_ACCESS_KEY`
- `MINIO_SECRET_KEY`
- `MINIO_BUCKET`
- `MINIO_SECURE`

Для локального режима:
```env
MINIO_ENDPOINT=http://minio:9000
MINIO_ACCESS_KEY=minioadmin
MINIO_SECRET_KEY=minioadmin
MINIO_BUCKET=prompt-assets
MINIO_SECURE=false
UPLOAD_MAX_BYTES=10485760
```

Профильные фотографии и прикрепленные пользователем документы сохраняются в S3/MinIO. Для документов backend дополнительно извлекает текст и передает его в сценарий агента вместе со свободным вводом пользователя.

### Local assets и inline-обработка
В Docker backend читает исходные prompt assets и seed-файлы из `/app`.
В локальном backend-скрипте `LOCAL_ASSETS_ROOT` указывает на папку `app` на хосте:

```env
LOCAL_ASSETS_ROOT=/app
PROCESS_REQUESTS_INLINE=false
```

В локальной backend run configuration можно использовать `PROCESS_REQUESTS_INLINE=true`, чтобы для разработки не запускать отдельный worker. При этом PostgreSQL, MinIO, Kafka и Qdrant остаются настоящими контейнерными сервисами.

### Реальный LLM вместо mock
Для локального запуска выберите провайдера, доступного из вашей сети. Если Gemini возвращает `User location is not supported for the API use`, используйте GigaChat:
```env
LLM_PRIMARY_PROVIDER=gigachat
LLM_FALLBACK_PROVIDER=
LLM_PROXY_URL=http://127.0.0.1:12334
GIGACHAT_AUTH_KEY=<твой ключ>
GIGACHAT_MODEL=GigaChat
```

Если Gemini доступен из вашей локации, можно использовать его:
```env
LLM_PRIMARY_PROVIDER=gemini
LLM_FALLBACK_PROVIDER=
LLM_PROXY_URL=http://127.0.0.1:12334
GEMINI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
GEMINI_API_KEY=<твой ключ>
GEMINI_MODEL=gemini-2.5-flash
```

### Seed-данные
По умолчанию backend на старте:
- создаёт таблицы
- создаёт bucket в MinIO
- загружает prompt assets
- заполняет агентов и question templates

Это управляется флагом:
```env
SEED_DATA=true
```

---

## Архитектурные упрощения в этом MVP

В первой версии специально упрощены следующие вещи:
- frontend использует agent API, список чатов и пользователя из backend
- frontend использует сценарии агента вместо ручного выбора технического режима пайплайна
- вложения пользователя поддержаны для текстовых файлов и текстовых PDF: файл сохраняется в S3/MinIO, извлечённый текст передаётся в сценарий агента
- JWT-аутентификация включена; полноценная матрица RBAC пока ограничена доступными ассистентами пользователя
- нет отдельного retrieval-сервиса
- нет rules stage
- нет Alembic-миграций, таблицы создаются автоматически на старте
- финальные Kafka-события публикуются отдельным outbox worker из таблицы `outbox_events`

---

## Prompt assets

Prompt assets лежат в репозитории:
- `app/prompts/auto/...`
- `app/prompts/medical/...`

На старте backend загружает их в MinIO и сохраняет метаданные в PostgreSQL.

В рантайме worker хранит не полный собранный prompt, а:
- список использованных prompt assets
- retrieval hits
- raw LLM response

LLM не является источником прямой перезаписи карточки страхового случая. Модель может вернуть `case_intake.case_patch`, но backend применяет его только через безопасное слияние в `insurance_case_records`: новые факты заполняют пустые поля, совпадающие значения игнорируются, а конфликтующие значения сохраняются в `client_data_json.conflicts`.

---

## База знаний

Для MVP seed-корпус базы знаний хранится в JSON-файлах:
- `app/knowledge_bases/auto_insurance_kb.json`
- `app/knowledge_bases/medical_insurance_kb.json`

На старте backend индексирует эти файлы в Qdrant. Retriever в runtime работает в режимах `RAG_ONLY` и `PROMPTS_RAG` только через Qdrant.
В `auto_insurance_kb.json` chunk-и размечены через `doc_type`: `policy_rule` и `case_document` используются для `document_search`, `insurance_case` — для `case_search`.
Те же текстовые chunk-и синхронизируются в таблицу `knowledge_document_chunks`, чтобы документация была доступна не только в векторном хранилище, но и в PostgreSQL.

---

## Postman / ручное тестирование

Подходящие сценарии:
1. `GET /health`
2. `GET /api/v1/assistants`
3. `GET /api/v1/agent/scenarios`
4. `POST /api/v1/auth/login`
5. `GET /api/v1/auth/me`
6. `GET /api/v1/chats`
7. `POST /api/v1/agent/scenario-runs` со сценарием `case_analysis`
8. `POST /api/v1/agent/scenario-runs` со сценарием `document_search`
9. `POST /api/v1/agent/scenario-runs` со сценарием `case_search`
10. `GET /api/v1/chats/{chat_id}`
11. `POST /api/v1/analysis-requests` в режиме `PROMPTS_ONLY`
12. `POST /api/v1/analysis-requests` в режиме `RAG_ONLY`
13. `POST /api/v1/analysis-requests` в режиме `PROMPTS_RAG`
14. `GET /api/v1/analysis-requests/{request_id}`
15. `GET /api/v1/analysis-results/{result_id}`
16. негативный кейс с неизвестным агентом
17. негативный кейс с пустым описанием
18. негативный кейс `document_search` или `case_search` без `chat_id` текущего кейса
19. негативный кейс доступа к агенту другого департамента

### Дополнительные триггеры mock LLM
Актуально только если явно включён `LLM_PRIMARY_PROVIDER=mock`.
Если в `case.description` присутствует:
- `TEST_FAIL_LLM` — worker завершит run ошибкой
- `TEST_INVALID_JSON` — mock вернёт невалидную структуру

---

## Структура проекта

```text
insurance_ai_mvp/
├── docker-compose.yml
├── .env.example
├── README.md
├── web/
│   ├── package.json
│   └── src/
└── app/
    ├── Dockerfile
    ├── requirements.txt
    ├── prompts/
    ├── knowledge_bases/
    └── src/
```

---

## Что можно развить дальше

Следующим шагом удобно добавить:
- rules stage
- расширенную RBAC-модель прав
- кейсовые вложения
- Alembic
- отдельный retrieval service
- real admin flows для управления агентами
