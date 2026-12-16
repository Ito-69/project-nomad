# AI proxy (чат на външен сървър, embeddings локално)

NOMAD поддържа **един** AI адрес (`ai.remoteOllamaUrl` в `kv_store`) и праща през него
и чата, и embeddings за Knowledge Base (RAG). Ако чат моделите са на външен OpenAI-съвместим сървър
(напр. llama.cpp router с `--models-max 1`) без embedding модел, RAG тихо не работи.

`nomad_ai_proxy` (`ai-proxy/proxy.py`, услуга `ai-proxy` в `compose.yml`) разделя заявките:

| Заявка | Къде |
|---|---|
| `/v1/embeddings`, `/api/embed`, модел с `embed` в името | `nomad_ollama:11434` (`nomic-embed-text:v1.5`) |
| всичко останало (чат, `/v1/chat/completions`, `/props`, ...) | `NOMAD_AI_CHAT_URL` от `.env` |
| `GET /v1/models` | обединен списък: чат моделите от чат сървъра + embed моделите от Ollama |
| `DELETE` / `/api/pull` към Ollama | **блокирани** (403), за да не се изтрие embedding моделът |

Ако чат сървърът не работи, RAG търсенето продължава да работи (само чатът дава 502).

## Настройка

Изисква локалния AI Assistant (Ollama) инсталиран от NOMAD (`nomad_ollama`) с `nomic-embed-text:v1.5`.

```sh
# .env: COMPOSE_PROFILES=ai-proxy и NOMAD_AI_CHAT_URL=http://YOUR_AI_SERVER:8080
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
