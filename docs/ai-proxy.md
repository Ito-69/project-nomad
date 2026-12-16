# AI proxy (чат на ai-server, embeddings локално)

NOMAD поддържа **един** AI адрес (`ai.remoteOllamaUrl` в `kv_store`) и праща през него
и чата, и embeddings за Knowledge Base (RAG). Чат моделите са на ai-server (`192.168.68.50:8080`,
llama.cpp router + gatekeeper, `--models-max 1`), а там няма embedding модел — RAG тихо не работи.

`nomad_ai_proxy` (`ai-proxy/proxy.py`, услуга `ai-proxy` в `compose.yml`) разделя заявките:

| Заявка | Къде |
|---|---|
| `/v1/embeddings`, `/api/embed`, модел с `embed` в името | `nomad_ollama:11434` (`nomic-embed-text:v1.5`) |
| всичко останало (чат, `/v1/chat/completions`, `/props`, ...) | `NOMAD_AI_CHAT_URL` (по подразбиране `http://192.168.68.50:8080`) |
| `GET /v1/models` | обединен списък: чат моделите от .50 + embed моделите от Ollama |
| `DELETE` / `/api/pull` към Ollama | **блокирани** (403), за да не се изтрие embedding моделът |

Ако .50 не работи, RAG търсенето продължава да работи (само чатът дава 502).

## Настройка

```sh
docker compose up -d ai-proxy
# Адресът се задава ДИРЕКТНО в MySQL — НЕ през Settings UI:
# configureRemote() в UI спира nomad_ollama (_stopLocalOllamaContainer), а тя е нужна за embeddings.
docker exec -e MYSQL_PWD=... nomad_mysql mysql -uroot nomad \
  -e "UPDATE kv_store SET value='http://nomad_ai_proxy:8080' WHERE \`key\`='ai.remoteOllamaUrl';"
docker restart nomad_admin   # OllamaService кешира URL-а при старт
```

Внимание: рестарт на `nomad_admin` по време на сваляне оставя BullMQ lock-а на задачата
(~30 мин). За веднага: `docker exec nomad_redis redis-cli DEL bull:downloads:<jobId>:lock`.

## Qdrant трябва да е в мрежата на NOMAD

Стари инсталации създават `nomad_qdrant` само в `bridge`; новият NOMAD търси `http://nomad_qdrant:6333`
по име → `ENOTFOUND`, Knowledge Base е „offline“. Поправка (без рестарт):

```sh
docker network connect project-nomad_default nomad_qdrant
curl -s http://localhost:8180/api/rag/health   # {"online":true}
```

След това: `curl -X POST http://localhost:8180/api/rag/sync` индексира липсващите ZIM-ове.
