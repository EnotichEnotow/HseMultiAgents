# Руководство по запуску и использованию

Все команды выполняются **из папки `homework2` в WSL (Ubuntu)**. На Windows-PowerShell сначала:

```powershell
wsl -d Ubuntu
cd /mnt/<диск>/<путь>/homework2     # например /mnt/d/projects/homework2
```

## 1. Установка (один раз)

```bash
sudo apt update && sudo apt install -y python3 python3-venv python3-pip   # если Python ещё нет
python3 -m venv .venv
source .venv/bin/activate              # активировать в каждом новом терминале
pip install -r requirements.txt        # PyYAML, mcp (официальный SDK), fastapi, uvicorn, httpx, mcp-server-time
```

Нужен Python 3.10 или новее. Без venv на Ubuntu 24.04 pip ругается на `externally-managed-environment`: используйте venv, как выше.

### Модель (.env)

`.env` лежит рядом с `agent.json` и игнорируется git. Создайте его из `.env.example` (`cp .env.example .env`) и впишите свой ключ:

```
OPENAI_BASE_URL=https://axo-buffet.inotsleep.com/v1
OPENAI_API_KEY=<ваш ключ>
OPENAI_MODEL=gpt-5.6-terra
OPENAI_REASONING_EFFORT=xhigh
OPENAI_TIMEOUT_SECONDS=300
```

- `gpt-5.6-terra` с reasoning ≠ none ходит через **Responses API**. Любая другая модель (например, Ollama `qwen3:4b`) ходит через **Chat Completions**.
- Для evals удобно снизить reasoning, одинаково для A и B: `export EVAL_REASONING_EFFORT=medium` перед `python3 -m evals run`.
- Запасной вариант — локальная Ollama (`ollama serve`, `OPENAI_BASE_URL=http://localhost:11434/v1/`, `OPENAI_MODEL=qwen3:4b`, `OPENAI_API_KEY=ollama`).

### Проверка установки

```bash
python3 -m unittest discover -s tests          # 162 теста, без сети и без LLM
python3 -m agent mcp                           # подключение MCP-серверов из mcp.json и их инструменты
python3 -m agent skills list                   # установленные скиллы
```

## 2. Конфигурация

| Файл | Что внутри |
|---|---|
| `agent.json` | режим по умолчанию (`safe`/`auto`), пути, включение скиллов/MCP/маркета, источники маркета (`check_enabled`, `auto_update`, `check_interval_minutes`, `check_on_start`), `update_policy` (правило решения уровня 9), настройки evals и UI. Секретов здесь нет. |
| `policy.json` | allow/deny для команд Bash и директорий, защищённые файлы, лимиты (запросы к модели, tool calls, побочные эффекты, размер вывода, таймаут Bash). Лежит вне workspace, агент его не меняет. |
| `mcp.json` | MCP-серверы: `command`, `args` (подстановки `{project}`, `{workspace}`, `{tracker_data}`), `cwd`, `env`, `env_allow`, `timeout_seconds`, `tools.allow/deny`, `side_effect_tools`, `enabled`. |
| `skills/` | установленные скиллы (`<name>/SKILL.md`), `installed.json` (источник/версия/ревизия/sha256/история), `.versions/` (все версии для отката), `.candidates/` (обновления, ждущие eval). |
| `.agent_state/` | состояние: `runs.sqlite3` (run'ы), `sessions/<id>/session.json` + `events.jsonl`, `system/events.jsonl` (маркет/обновления), `updates/<id>/` (решения уровня 9), `market_seen.json`, `skills_state.json` (вкл/выкл скиллов). |

### Подключить другой MCP-сервер без правки кода

Добавьте запись в `mcp.json`. Например, готовый `mcp-server-time` уже описан и выключен:

```json
"time": {
  "enabled": true,
  "command": "python3",
  "args": ["-m", "mcp_server_time", "--local-timezone=Europe/Moscow"],
  "tools": {"allow": ["get_current_time", "convert_time"], "deny": []},
  "side_effect_tools": []
}
```

После этого выполните `python3 -m agent mcp`. Его инструменты появятся как `mcp__time__get_current_time` и т. д. Инструменты, которых нет в `allow` (у time это `get_time_ago`), модели не показываются. То же самое можно сделать во вкладке **MCP** веб-интерфейса.

### Добавить свой скилл

```bash
mkdir skills/grade-calculator
cat > skills/grade-calculator/SKILL.md <<'EOF'
---
name: grade-calculator
description: Считать средний балл по оценкам из файла. Использовать, когда просят посчитать средний балл.
metadata:
  version: "1.0.0"
---
1. Прочитай файл с оценками.
2. Посчитай среднее и сохрани в out/grades.md.
EOF
python3 -m agent skills list      # скилл виден; в чате он доступен со следующего сообщения
```

Если `SKILL.md` некорректный, появится понятная ошибка `[!] … : причина`, а остальные скиллы продолжат работать.

## 3. Интерактивный режим (основной)

```bash
python3 -m agent chat                    # режим из agent.json (safe)
python3 -m agent chat --mode auto
python3 -m agent chat --no-skills        # версия A: без каталога скиллов и загрузчика
python3 -m agent chat --session s_xxxx   # продолжить сохранённую сессию
```

Пишите задачи обычным текстом. Контекст диалога сохраняется: каждое сообщение — новый `run_id` в той же сессии. В режиме safe агент спрашивает перед записью, MCP-изменениями и установкой скилла: `y` — разрешить, любой другой текст — причина отказа (она уйдёт модели).

Команды внутри чата:

| Команда | Что делает |
|---|---|
| `/stats` | статистика сессии: скиллы, инструменты, MCP, токены по run и сессии, полнота usage |
| `/doctor` | разбор сессии доктором |
| `/skills` | установленные скиллы, версии, источник, хеш |
| `/mcp` | серверы и инструменты (с allow/deny и побочными эффектами) |
| `/market` | каталог маркета |
| `/updates` | кандидаты обновлений и решения |
| `/rollback <скилл>` | откат скилла на предыдущую версию |
| `/plan <запрос>` | запуск в Plan Mode (план → утверждение `y` / `n` / `r <замечание>`) |
| `/mode safe\|auto` | сменить режим сессии |
| `/session` | метаданные сессии и путь к журналу |
| `/exit` | выход (сессия сохранена) |

Примеры запросов для трекера:
- «Выгрузи ID всех задач исполнителя anna со статусом open в файл out/anna-open.json» (export-task-ids + MCP).
- «Подготовь недельную сводку по трекеру и сохрани в out/report.md» (weekly-status-report).
- Уточнение после него: «Добавь в сводку, у кого больше всего просрочек» (новый run, контекст сохранён).
- «Посчитай, сколько задач у каждого исполнителя, и сохрани в out/assignees.json» (подходящего скилла нет).
- «Найди в маркете скилл для плана по дедлайнам и установи его» (market_search + market_install).

### Неинтерактивный режим (один запуск)

```bash
python3 -m agent once "Выгрузи ID задач anna со статусом open в out/anna-open.json" --mode auto
python3 -m agent once "..." --no-skills --answer y   # фиксированный ответ на подтверждения
```

## 4. Журнал, статистика, доктор

```bash
python3 -m agent sessions                       # список сессий
python3 -m agent events  s_xxxx                 # журнал (кратко); --json — построчно JSON
python3 -m agent stats   s_xxxx                 # статистика; --json — машинный формат
python3 -m agent doctor  s_xxxx                 # находки доктора; --json
```

Журнал лежит в `.agent_state/sessions/<session_id>/events.jsonl`. Формат и типы событий описаны в README (раздел «Формат журнала событий»).

## 5. Маркет и обновления

```bash
python3 -m agent market list                    # каталог (что установлено)
python3 -m agent market search "план дедлайн"   # поиск не установленных
python3 -m agent market install deadline-planner
python3 -m agent market check                   # принудительная проверка (новинки и обновления)
python3 -m agent market auto                    # «автоматическая» проверка: только если истёк интервал
python3 -m agent market status                  # источники, ревизии, время проверок, кандидаты
python3 -m agent market set study-market auto_update false     # выключить автообновление источника
python3 -m agent market set study-market check_enabled false   # выключить проверку источника
python3 -m agent market set study-market check_interval_minutes 5
```

Автоматическая проверка срабатывает при старте чата и UI, а также по интервалу: в чате — перед каждым сообщением, в UI — фоновым таймером раз в минуту.

**Демонстрация новой версии маркета:**

```bash
python3 scripts/market_switch.py v2     # опубликовать v2: weekly-status-report 1.1.0 + новый overdue-reminder + битый broken-skill
python3 -m agent market check           # skill_update_found, market_new_skill, кандидат обновления (gate=eval)
python3 -m agent market check           # повтор: без дубликатов и переустановок
```

**Проверка обновления через eval (уровень 9):**

```bash
python3 -m agent updates list                                    # кандидаты
python3 -m agent updates evaluate weekly-status-report           # 5 сценариев × 3 trials × OLD/NEW = 30 запусков
python3 -m agent updates evaluate weekly-status-report --trials 1 --cases c2,c4   # быстрый прогон для проверки
python3 -m agent updates history                                 # решения и причины
python3 -m agent skills versions weekly-status-report
python3 -m agent skills rollback weekly-status-report            # откат принятого обновления
```

Правило решения задаётся в `agent.json → update_policy`: `max_token_growth`, `require_complete_usage`, `trials`, `cases`. Если `auto_evaluate: true`, при появлении кандидата eval запускается сам в фоне (удобно в UI).

**Сброс к исходному состоянию** (маркет v1, три скилла, без кандидатов и решений):

```bash
python3 scripts/reset_skills.py
```

### Онлайн-маркет SkillsMP

Источник `skillsmp` в `agent.json` → `market.sources`:

```json
{"id": "skillsmp", "type": "skillsmp", "api_url": "https://skillsmp.com/api/v1",
 "github_api": "https://api.github.com", "github_raw": "https://raw.githubusercontent.com",
 "watch_queries": ["task tracker", "weekly status report", "deadline planning"],
 "results_per_query": 5, "search_limit": 10, "max_files": 40, "max_skill_bytes": 1000000,
 "timeout_seconds": 20, "check_enabled": true, "check_on_start": true,
 "check_interval_minutes": 60, "auto_update": true}
```

```bash
python3 -m agent market search weekly status report     # локальный каталог + SkillsMP
python3 -m agent market install deal-tracker            # по имени
python3 -m agent market install <id-из-поиска>          # по id, если имена совпадают у разных авторов
python3 -m agent market install deadline-planner study-market   # явно из локального источника
python3 -m agent market check                           # новинки по watch_queries, обновления по новому коммиту
```

В UI: вкладка «Скиллы и маркет» → «Поиск в маркете» → «Установить». Агент сам ищет и ставит скиллы инструментами `market_search` / `market_install` (в safe — с подтверждением).

Без ключей: SkillsMP — анонимно, GitHub API — 60 запросов в час. Если лимит кончился, будет `market_error` с подсказкой; можно добавить в `.env` `GITHUB_TOKEN=` и `SKILLSMP_API_KEY=`. Если raw.githubusercontent.com отвечает 429, файлы берутся через GitHub API.

## 6. Evals (A/B)

```bash
python3 -m evals list                                  # сценарии
export EVAL_REASONING_EFFORT=medium                    # (опционально) одинаково для A и B
python3 -m evals run                                   # 5 сценариев × 3 trials × A/B = 30 запусков
python3 -m evals run --cases c1,c2,c3 --name level4    # 18 запусков (обязательный набор уровня 4)
python3 -m evals run --resume evals/results/<папка>    # продолжить: сохранённые trials не повторяются
python3 -m evals summary evals/results/<папка>         # пересобрать summary.md
```

Результаты лежат в `evals/results/<имя>/`:
- `config.json` — модель, версии и конфигурации A/B;
- `results.jsonl` — одна строка на trial;
- `summary.md` / `summary.json` — автоматическая сводка;
- `trials/<case>__<A|B>__<n>/` — копия workspace после попытки и `state/…/events.jsonl` (журнал trial);
- `skills_snapshot/` — замороженные скиллы версии B.

Перед запуском заполните гипотезу и зафиксируйте конфигурацию в `evals/HYPOTHESIS.md`.

## 7. Веб-интерфейс

```bash
python3 -m agent ui                 # http://127.0.0.1:8765
python3 -m agent ui --port 9000
```

Откройте адрес в браузере Windows (WSL пробрасывает localhost). Вкладки:
- **Диалог** — сессии, чат, подтверждения и Plan Mode, живая лента событий.
- **Скиллы и маркет** — вкл/выкл, версии, откат, источники маркета (проверка, автообновление, интервал), «Проверить сейчас», каталог с установкой, новинки.
- **MCP** — серверы из `mcp.json` (вкл/выкл, добавление), инструменты со схемами и доступом.
- **Статистика и доктор** — токены по run и сессии, вызовы, находки.
- **Обновления** — кандидаты, «Проверить через eval», решения с правилами, откат.
- **Evals** — запуск A/B в фоне, прогоны, таблица trials со ссылкой на журнал каждого.
- **Настройки** — `agent.json` (ключ не показывается и не принимается), просмотр `policy.json`.

## 8. Команды ДЗ 1 (coding agent) сохранены

```bash
python3 -m agent run --mode safe "Исправь расчёт итоговой стоимости заказа ... запусти тесты."
python3 -m agent approve-plan RUN_ID
python3 -m agent approve RUN_ID          # / reject RUN_ID --reason "..."
python3 -m agent status RUN_ID
python3 -m agent resume RUN_ID
python3 -m agent resolve RUN_ID retry|fail|abort
```

Состояние ДЗ 1 хранится отдельно, в `.agent_state/hw1_runs.sqlite3`. Демо-копия: `python3 demo_prepare.py`.

## 9. Частые проблемы

| Симптом | Причина / решение |
|---|---|
| `ModuleNotFoundError: mcp` / `fastapi` | не активирован venv или не выполнен `pip install -r requirements.txt` |
| `[mcp] Ошибка tracker/connect` | смотрите `.agent_state/sessions/<id>/mcp/tracker.stderr.log`; чаще всего не установлен `mcp` |
| `model HTTP 400` | шлюз не принял параметры; для terra нужен `OPENAI_REASONING_EFFORT` ≠ max |
| `403 host is not on the allow list` | сеть не пускает к шлюзу; запускайте из своей WSL, а не из песочницы |
| `run ... is waiting` | в сессии есть неотвеченное подтверждение; ответьте на него |
| порт занят в UI | `python3 -m agent ui --port 8877` |
