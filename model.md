# Как подключить настоящую модель

Агенту нужен сервис с **OpenAI-compatible Chat Completions API**, который поддерживает tool calling. Python-код отправляет туда сообщения и описания инструментов; сервис возвращает текст или список вызовов. Никакого обучения модели не требуется. Клиент находится в `agent/model.py`.

Используются следующие переменные окружения:

| Переменная | Что означает |
| --- | --- |
| `OPENAI_BASE_URL` | Адрес API, обычно оканчивается на `/v1/`. |
| `OPENAI_API_KEY` | Ключ доступа. Для локальной Ollama подходит строка `ollama`. |
| `OPENAI_MODEL` | Имя модели, которое ожидает сервер. |
| `OPENAI_TIMEOUT_SECONDS` | Необязательный предел ожидания одного ответа модели; по умолчанию 300 секунд. |
| `OPENAI_PLAN_FORMAT` | Формат ответа при планировании: `json_schema` (по умолчанию для Ollama), `json_object` или `none`, если другой совместимый сервис не принимает `response_format`. |

## Бесплатный локальный вариант: Ollama

Если весь агент работает в Ubuntu/WSL, установите [Linux-версию Ollama](https://ollama.com/download/linux) там же:

```bash
curl -fsSL https://ollama.com/install.sh | sh
```

В одном терминале Ubuntu выполните:

```bash
ollama pull qwen3:4b
ollama serve
```

Если установленная Ollama уже держит сервер в фоне, повторный `ollama serve` не нужен. Во втором терминале, где запускается агент, установите настройки:

```bash
export OPENAI_BASE_URL=http://localhost:11434/v1/
export OPENAI_API_KEY=ollama
export OPENAI_MODEL=qwen3:4b
export OPENAI_TIMEOUT_SECONDS=300
```

В PowerShell синтаксис такой:

```powershell
$env:OPENAI_BASE_URL = "http://localhost:11434/v1/"
$env:OPENAI_API_KEY = "ollama"
$env:OPENAI_MODEL = "qwen3:4b"
$env:OPENAI_TIMEOUT_SECONDS = "300"
```

После этого запустите команду из [check.md](check.md). API-ключ `ollama` — просто непустая строка для совместимости клиента; покупать токены для локальной модели не требуется. Модель запускается на вашем компьютере, поэтому скорость зависит от его ресурсов. Для Windows+WSL проверьте, что адрес `localhost:11434` доступен именно из среды, где запущен Python-агент.

## Другой совместимый сервис

Если у вас есть бесплатный учебный или корпоративный доступ, укажите его `OPENAI_BASE_URL`, `OPENAI_API_KEY` и `OPENAI_MODEL`. Сервис должен поддерживать поле `tools` в Chat Completions и возвращать `tool_calls`. Если он не поддерживает `response_format` для JSON-схемы, установите `OPENAI_PLAN_FORMAT=json_object` или `OPENAI_PLAN_FORMAT=none`; runtime всё равно самостоятельно проверяет план. Сам код агента менять не нужно.

Не записывайте действительный ключ в `policy.json`, исходники, README или Git. Файл `.env.example` содержит только пример, а `.env` исключён из Git. Этот проект сам не читает `.env`; переменные надо экспортировать в терминале до запуска.

## Почему тесты работают без модели

`ScriptedModel` в `agent/model.py` выдаёт заранее подготовленные ответы. Это позволяет проверять agent loop, безопасность, бюджеты и восстановление без сети и платы за запросы. Для показа работы на защите используйте настоящую модель и свежую копию контрольного workspace.
