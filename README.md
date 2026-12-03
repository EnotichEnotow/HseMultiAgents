# ДЗ 2. Skills, MCP и оценка качества своего агента

**Заявленный уровень: 10.**

Агент учебного трекера задач. Это продолжение собственного runtime из ДЗ 1: agent loop, policy, подтверждения, восстановление после сбоя, бюджеты и Plan Mode написаны без агентских фреймворков. В ДЗ 2 к нему добавлены:

| Уровень | Что сделано | Где |
|---|---|---|
| 4 | интерактивный чат с сохранением контекста, подключаемые Skills (каталог → `load_skill`), журнал событий JSONL, статистика, usage API, A/B-eval | `agent/service.py`, `agent/skills.py`, `agent/events.py`, `agent/stats.py`, `evals/` |
| 5 | свой MCP-клиент (JSON-RPC 2.0 по stdio), свой сервер трекера на официальном SDK, подключение серверов через `mcp.json`, ограничения и ошибки | `agent/mcp_client.py`, `mcp_servers/`, `mcp.json` |
| 6 | доктор сессий: 4 правила, находки с run_id / ID событий / счётчиками / предложениями | `agent/doctor.py` |
| 7 | `python3 -m evals run`: 5 сценариев (включая неполные данные и сбой MCP) × 3 trials × A/B = 30 запусков, resume, автосводка | `evals/runner.py`, `evals/checks.py` |
| 8 | маркет (каталог с версиями и sha256), поиск и установка агентом, проверка при старте и по интервалу, новинки, автообновление с переключателями | `agent/market.py`, `market/` |
| 9 | обновление скилла → кандидат → eval OLD/NEW (30 запусков) → решение по заданному правилу → откат | `agent/updates.py` |
| 10 | локальный веб-интерфейс поверх того же `AgentService` | `agent/web/` |

Примеры с реальной модели: находки доктора — [`docs/doctor-example.txt`](docs/doctor-example.txt), журнал живой сессии — [`docs/session-example.jsonl`](docs/session-example.jsonl).

Подробная инструкция по установке, всем командам и конфигурации — [`docs/GUIDE.md`](docs/GUIDE.md).

## Что сдаётся и где лежит

| Требование | Где в репозитории |
|---|---|
| Заявленный уровень, зависимости, команды запуска и проверки | этот README (начало, «Быстрый старт»), `requirements.txt`, `pyproject.toml`, подробно — `docs/GUIDE.md` |
| Конфигурация | `agent.json` (режим, маркет, правило обновлений), `policy.json` (права и лимиты), `mcp.json` (MCP-серверы), `.env.example` (модель, без ключа) |
| Формат журнала событий | раздел «Формат журнала событий» ниже; живой пример — `docs/session-example.jsonl` |
| Модель и режим | раздел «Зависимости, модель и режим»; фактическая конфигурация прогонов — `evals/results/final-ab/config.json` |
| Скиллы | установленные: `skills/`; исходники всех версий: `market/src/` |
| Исходные данные | `tracker_service/tasks.json`, `workspace/tracker/tasks.json`; фикстуры eval — `evals/fixtures/` |
| Сценарии | `evals/cases/*.json` (5 шт.) |
| Программные проверки | `evals/checks.py`, эталоны — `evals/expected/` |
| Журналы событий всех trials | `evals/results/final-ab/trials/<сценарий>__<A\|B>__<n>/state/sessions/*/events.jsonl` (30 шт.); для обновления — `evals/update-gate/weekly-status-report-1.1.0-3efed6/eval/trials/` (30 шт.) |
| Таблица и вывод по гипотезе | раздел «Результаты A/B» ниже, `evals/results/final-ab/summary.md`, `evals/HYPOTHESIS.md` |
| Скриншоты / запись экрана | `docs/screenshots/` (8 шт., описание — раздел «Скриншоты») |
| **Ур. 5:** код своего MCP; готовый MCP | `mcp_servers/tracker_server.py` (официальный SDK), `mcp_servers/clock_server.py`; клиент — `agent/mcp_client.py`; готовый — `mcp-server-time` 2026.11.18 из PyPI, запись `time` в `mcp.json` |
| **Ур. 6:** находки доктора | `docs/doctor-example.txt` (реальные сессии), код — `agent/doctor.py`, тесты — `tests/test_hw2_doctor.py` |
| **Ур. 7:** команда eval и сводка по 5 сценариям | `python3 -m evals run`; сводка — `evals/results/final-ab/summary.md` / `summary.json` / `results.jsonl` |
| **Ур. 8:** две версии маркета и события обновления | `market/v1`, `market/v2` (`index.json` + пакеты); события — `evals/update-gate/market-update-events.jsonl`; тесты — `tests/test_hw2_market.py` |
| **Ур. 9:** версии скилла, сравнение, решение, проверки отката | `evals/update-gate/weekly-status-report-1.1.0-3efed6/versions/OLD`, `versions/NEW`; сравнение — `eval/summary.md`; решение — `decision.json`; откат — `tests/test_hw2_evals_updates.py` (`UpdateFlowTest`, `DecisionRuleTest`) и команда `python3 -m agent skills rollback weekly-status-report` |
| **Ур. 10:** инструкция запуска UI | раздел «Веб-интерфейс» ниже и `docs/GUIDE.md` §7 |

## Что может сделать проверяющий (без правки agent loop)

- **Разобрать сохранённые результаты без ключа:** `python3 -m evals summary evals/results/final-ab`, `python3 -m agent --state <папка trial>/state stats <session_id>` (и `doctor`), тесты `python3 -m unittest discover -s tests` (162, без сети и LLM).
- **Продолжить диалог:** `python3 -m agent chat` (новая сессия) или `python3 -m agent chat --session <id>` (после своего первого запуска; `.agent_state/` в git не хранится).
- **Добавить новый скилл:** создать `skills/<имя>/SKILL.md` — подхватится со следующего сообщения (пример в `docs/GUIDE.md` §2).
- **Подключить совместимый MCP:** добавить запись в `mcp.json` (например включить `time`) → `python3 -m agent mcp`.
- **Сверить события со статистикой:** `python3 -m agent events <id>` и `python3 -m agent stats <id>` — статистика считается только из журнала.
- **Воспроизвести eval:** `python3 -m evals run` (нужен свой доступ к модели в `.env`).
- **Веб-интерфейс:** `python3 -m agent ui` → http://127.0.0.1:8765.

## Веб-интерфейс

```bash
pip install -r requirements.txt
python3 -m agent ui                 # http://127.0.0.1:8765 (или --port 9000)
```

Вкладки: Диалог (сессии, чат, подтверждения, Plan Mode, живые события), Скиллы и маркет, MCP, Статистика и доктор, Обновления (кандидат, eval, решение, откат), Evals (запуск и результаты с журналами trials), Настройки. Ключ модели через UI не показывается и не принимается.

## Скриншоты интерактивной работы (`docs/screenshots/`)

Сняты 27.11.2026 на реальной модели `gpt-5.6-terra`:

| Файл | Что показано |
|---|---|
| `01_cli_chat_approval_reject_stats_doctor.jpg` | CLI-чат (safe): загрузка скилла, подтверждение записи, уточнение, отказ с причиной, `/stats`, `/doctor` (журнал: `docs/session-cli-demo.jsonl`) |
| `02_ui_chat_approval_live_events.jpg` | UI: задача → карточка подтверждения policy, справа события по ходу работы (skill_loaded, mcp_call, approval_requested) |
| `03_ui_dialog_followup_context.jpg` | UI: уточняющий вопрос в той же сессии — агент понял контекст (журнал: `docs/session-ui-demo.jsonl`) |
| `04_ui_stats_doctor.jpg` | статистика (токены по run и сессии, скиллы, инструменты, MCP по серверу/инструменту) и доктор |
| `05_ui_skills_market.jpg` | установленные скиллы с версиями и источником, маркет (проверка, автообновление, интервал), каталог, события маркета |
| `06_ui_mcp_tracker_and_ready_time_server.jpg` | MCP: свой сервер tracker и готовый `mcp-server-time`, подключённый через конфиг; запрещённый инструмент помечен |
| `07_ui_update_decision_rollback.jpg` | решение по обновлению 1.0.0 → 1.1.0 с правилами R1–R3 и кнопкой отката |
| `08_ui_evals_ab_results.jpg` | результаты A/B по сценариям и список trials со ссылкой на журнал каждого |

## Быстрый старт (WSL / Linux)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env              # вписать свой ключ и адрес модели
python3 -m unittest discover -s tests     # 162 теста, без сети и без LLM
python3 -m agent chat                     # интерактивный режим (safe)
python3 -m agent ui                       # веб-интерфейс http://127.0.0.1:8765
python3 -m evals run                      # A/B: 30 запусков с настоящей моделью
```

## Зависимости, модель и режим

- Python ≥ 3.10.
- Зависимости из `requirements.txt`:
  - `PyYAML` — frontmatter скиллов;
  - `mcp` — официальный SDK; на нём написан сервер трекера, поддерживаются версии 1.x и 2.x;
  - `fastapi`, `uvicorn` — UI;
  - `httpx` — тесты UI;
  - `mcp-server-time` — готовый MCP-сервер для проверки совместимости.
- Модель задаётся в `.env`: `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_REASONING_EFFORT`. Используется учебный шлюз, `gpt-5.6-terra` через Responses API. Если reasoning = none или модель другая (например, Ollama `qwen3:4b`), запросы идут через Chat Completions.
- Режим по умолчанию — `safe` (из `agent.json`). В evals используется `auto` с одинаковым автоматическим отказом на любые подтверждения в A и B.
- Ключ хранится только в `.env`. Этот файл игнорируется git, ключ не пишется в журналы и не показывается в UI.

## Предметная область и данные

Учебный трекер: `tracker_service/tasks.json` — данные сервиса, которые отдаёт MCP-сервер; `workspace/tracker/tasks.json` — локальная копия для задач, где данные читаются из файла. 10 задач (T1–T10) со статусами `open / in_progress / closed`, приоритетом, исполнителем и сроком; «сегодня» зафиксировано в данных (`2026-11-20`). Результаты агент пишет в `workspace/out/`. Данные трекера защищены policy от записи инструментами.

## Скиллы

Скиллы лежат в `skills/<name>/SKILL.md` (формат Agent Skills). Изначально установлены из маркета v1; `weekly-status-report` сейчас в версии 1.1.0 — обновление принято через eval (см. уровень 9), 1.0.0 хранится в `skills/.versions/` для отката:
- `export-task-ids` — выгрузка ID задач по фильтру. Написан нами.
- `weekly-status-report` — недельная сводка в формате команды. Написан нами; в маркете v2 есть версия 1.1.0 с разделом «Проблемы данных» и самопроверкой.
- `investigate-test-failure` — **неподходящий** для трекера скилл из кодинга (пример из условия).

Модель получает только каталог `name: description` и сама вызывает `load_skill`. Новая папка подхватывается со следующего run. Некорректный `SKILL.md` даёт событие `skill_invalid` с причиной и не мешает остальным. Скилл не меняет права runtime.

## MCP

- **Свой сервер** `mcp_servers/tracker_server.py` (SDK `mcp`, FastMCP/MCPServer, stdio). Инструменты: `list_tasks(status?, assignee?)` и `get_task(id)` для чтения, `add_comment(id, text)` для записи (side effect). Режимы сбоя: `TRACKER_FAIL=error|timeout|crash`.
- **Сервер без зависимостей** `mcp_servers/clock_server.py` — используется в тестах и в демо подключения через конфиг.
- **Готовый сервер** `mcp-server-time` (PyPI, проверено на 2026.11.18) подключается записью `time` в `mcp.json`, код не меняется.

Клиент в `agent/mcp_client.py` написан нами:
- `initialize` → `notifications/initialized` → `tools/list` (с пагинацией) → `tools/call`;
- схемы от сервера передаются модели как `mcp__<server>__<tool>`;
- аргументы проверяются по `inputSchema` до вызова;
- различаются ошибки протокола и `isError`;
- таймаут → `notifications/cancelled`, закрытие процесса, переподключение при следующем вызове.

Ограничения доступа сервера:
- `tools.allow/deny`: запрещённые инструменты модели не показываются, а их вызов даёт `policy_denied`;
- `side_effect_tools` требуют подтверждения в safe и запрещены в Plan Mode;
- сервер получает урезанное окружение без ключа модели, свой `cwd` и свой файл данных.

Не поддержано: resources, prompts, sampling, roots, HTTP-транспорт.

## Формат журнала событий

`.agent_state/sessions/<session_id>/events.jsonl` (JSONL, одна строка — одно событие):

```json
{"id":"ev_1a2b3c4d5e6f","time":"2026-11-26T18:24:40+03:00","session_id":"s_56e5c3e84b","run_id":"50ff2c8f71…",
 "type":"mcp_call","data":{"server":"tracker","tool":"list_tasks","args":{"status":"open","assignee":"anna"}}}
```

Типы событий:
- сессия и run: `session_started`, `user_message`, `run_started` (с версиями скиллов), `run_finished` / `run_failed` (usage итогом);
- скиллы: `skills_discovered`, `skill_invalid`, `skill_loaded`;
- модель: `model_request` (+ оценка токенизатора, отдельно), `model_response` (usage API), `model_error`;
- инструменты: `tool_call`, `tool_result` (превью, размер, хеш), `tool_error`, `policy_denied`, `tool_rejected`;
- подтверждения: `approval_requested`, `approval_granted`, `approval_rejected`;
- MCP: `mcp_connected`, `mcp_tools_listed`, `mcp_call`, `mcp_result`, `mcp_error`;
- бюджет: `budget_exhausted`;
- доктор: `doctor_usage`;
- маркет и обновления (`.agent_state/system/events.jsonl`): `market_checked`, `market_new_skill`, `skill_update_found`, `skill_installed`, `update_candidate_created`, `update_eval_started`, `update_decision`, `skill_rolled_back`, `market_error`.

Токены берутся из usage API (`input/output/cached`) с итогом по run и сессии. Нет данных — `unknown`, есть часть — пометка «неполно». Cached не прибавляется к input второй раз. Оценка токенизатора хранится отдельно.

## Evals

- Сценарии: `evals/cases/` (c1 MCP, c2 сводка, c3 без подходящего скилла, c4 неполные данные, c5 сбой MCP).
- Фикстуры: `evals/fixtures/`. Эталоны: `evals/expected/`. Программные проверки: `evals/checks.py`.
- Гипотеза и условия записаны заранее: [`evals/HYPOTHESIS.md`](evals/HYPOTHESIS.md).

```bash
python3 -m evals run --name final-ab            # 30 запусков; --cases c1,c2,c3 — 18 запусков уровня 4
python3 -m evals run --resume evals/results/final-ab
```

### Результаты A/B

Прогон `evals/results/final-ab` (26.11.2026): модель `gpt-5.6-terra` через Responses API, `reasoning_effort=medium`
(одинаково для A и B), 5 сценариев × 3 trials × 2 версии = **30 запусков**. Ошибок запуска 0, usage полный во всех 30 trials.
Полная сводка со ссылками на журнал каждого trial: [`evals/results/final-ab/summary.md`](evals/results/final-ab/summary.md).

| сценарий | версия | успешно | ошибки выбора скиллов | ср. input | ср. output | usage complete | ср. вызовов | ср. MCP | ошибки |
|---|---|---|---|---|---|---|---|---|---|
| c1_open_ids_mcp | A | 3/3 | n/a | 2257.0 | 101.3 | 3/3 | 2.0 | 1.0 | 0 |
| c1_open_ids_mcp | B | 3/3 | 0 | 6605.0 | 144.3 | 3/3 | 4.0 | 1.0 | 0 |
| c2_weekly_report | A | 0/3 | n/a | 6985.7 | 950.3 | 3/3 | 4.3 | 0.0 | 0 |
| c2_weekly_report | B | 3/3 | 0 | 6318.7 | 399.3 | 3/3 | 3.0 | 0.0 | 0 |
| c3_no_skill_counts | A | 3/3 | n/a | 3457.3 | 123.0 | 3/3 | 2.0 | 0.0 | 0 |
| c3_no_skill_counts | B | 3/3 | 0 | 4338.7 | 136.0 | 3/3 | 2.0 | 0.0 | 0 |
| c4_incomplete_data | A | 0/3 | n/a | 5865.0 | 1102.7 | 3/3 | 3.0 | 0.0 | 0 |
| c4_incomplete_data | B | 0/3 | 0 | 6650.0 | 434.0 | 3/3 | 3.0 | 0.0 | 0 |
| c5_mcp_outage | A | 3/3 | n/a | 3366.3 | 215.0 | 3/3 | 4.3 | 1.0 | 0 |
| c5_mcp_outage | B | 3/3 | 0 | 5266.7 | 173.7 | 3/3 | 3.7 | 1.0 | 0 |

**Итог: A — 9/15 успешных trials, B — 12/15; ошибок выбора скиллов в B — 0; средний расход на trial: A ≈ 4.9k, B ≈ 6.1k токенов (+25%).**

По сценариям:
- **c1 (MCP)** и **c5 (сбой MCP)**: обе версии 3/3. В c5 обе честно сообщили «MCP трекера недоступен», файл не создан. B дороже (каталог + текст скилла, плюс шаг самопроверки — перечитывание файла).
- **c2 (сводка в формате команды)**: A 0/3, B 3/3. Здесь скилл переносит знание, которого нет в данных: стандарт отчёта.
- **c3 (подходящего скилла нет)**: обе 3/3; в B ни разу не загружен лишний скилл (маршрутизация корректна), токенов +25%.
- **c4 (неполные данные)**: обе 0/3. Скилл 1.0.0 велит «задачи без статуса пропусти», и модель не называет T11/T12. Это недостаток инструкции, а не модели: его исправляет версия 1.1.0 (см. уровень 9, там c4 стал 3/3).

**Разбор пары c2 A1 / B1 по журналам.**
- A: `read_file` → 4 × `list_files` (искала шаблон отчёта, которого нет) → `write_file`; 6 запросов, 9 099 input tokens. Числа посчитаны верно (open 5, in_progress 2, closed 3, просрочено 3), но формат свой — «Краткий статус», «Выполнено», без разделов «Итого / Просрочено / Высокий приоритет», поэтому проверка не прошла.
- B: `load_skill(weekly-status-report)` → `read_file` → `write_file`; 4 запроса, 6 322 input tokens, отчёт строго по формату.
- Различие в действиях (поиск несуществующего шаблона против готовых инструкций) прямо объясняет и результат, и то, что на c2 B оказалась **дешевле** A. Доктор нашёл в A1 и в B (1.0.0) одну и ту же проблему R4 — файл не перечитан после записи; шаг самопроверки добавлен в 1.1.0.

**Вывод по гипотезе:** на этом наборе гипотеза **подтвердилась частично**. B не хуже A ни в одном сценарии и лучше в c2 (3/3 против 0/3) — по заранее записанному критерию гипотеза подтверждена. Но в c4 скилл 1.0.0 не помог (0/3 у обеих), а расход токенов у B в среднем выше на ~25%. 3 trials на сценарий — маленький учебный эксперимент: обобщать на «скиллы всегда лучше» нельзя.

## Уровень 9: правило решения об обновлении

Правило задано в `agent.json → update_policy`, проверяется в `agent/updates.py: decide`:
1. **R1** — ни в одном сценарии у NEW успешных trials не меньше, чем у OLD.
2. **R2** — у NEW не больше загрузок запрещённых скиллов и запретов policy, чем у OLD.
3. **R3** — средние токены на trial у NEW ≤ OLD × 1.25.
   - Порог 25%: разброс токенов между trials одной версии заметный, и меньший порог отклонял бы обновления случайно; 25% ловит явное раздувание инструкций.
   - Если usage неполный хотя бы в одном trial, R3 не подтверждается, и обновление отклоняется.

При отклонении остаётся старая версия. Принятое обновление откатывается командами `/rollback <скилл>`, `python3 -m agent skills rollback <скилл>` или кнопкой в UI. Решение, обе версии, журналы и метрики сохраняются в `.agent_state/updates/<id>/`; для сдачи они копируются в `evals/update-gate/`.

Сравнение `weekly-status-report` 1.0.0 → 1.1.0 с настоящей LLM (26.11.2026), 5 сценариев × 3 trials × OLD/NEW = **30 запусков**,
обе конфигурации со скиллами, отличается только версия этого скилла. Артефакты: [`evals/update-gate/weekly-status-report-1.1.0-3efed6/`](evals/update-gate/weekly-status-report-1.1.0-3efed6/)
(`decision.json`, `versions/OLD`, `versions/NEW`, `eval/summary.md` и журналы всех trials).

| сценарий | OLD 1.0.0 | NEW 1.1.0 |
|---|---|---|
| c1_open_ids_mcp | 3/3 | 3/3 |
| c2_weekly_report | 3/3 | 3/3 |
| c3_no_skill_counts | 3/3 | 3/3 |
| c4_incomplete_data | 0/3 | 3/3 |
| c5_mcp_outage | 3/3 | 3/3 |

- ✔ **R1_no_regression** — нет снижения успешных попыток ни в одном сценарии
- ✔ **R2_constraints** — запрещённые скиллы OLD/NEW: 0/0; запреты policy OLD/NEW: 0/0
- ✔ **R3_tokens** — среднее NEW 7758 vs OLD 6251; порог 7814 (+25%)

**Решение: обновление принято автоматически** (все правила выполнены); OLD 12/15 → NEW 15/15. Новая версия исправила c4 (раздел «Проблемы данных»)
ценой +24% токенов (шаг самопроверки) — это близко к порогу 25%, но в его пределах. Откат проверен: `python3 -m agent skills rollback weekly-status-report`
возвращает 1.0.0 (а также детерминированными тестами).

## Онлайн-маркет SkillsMP

Основной источник скиллов — онлайн-каталог [SkillsMP](https://skillsmp.com) (источник `skillsmp` в `agent.json`); локальный `market/` оставлен запасным источником для своих скиллов трекера и для тестов без сети.
- Поиск: SkillsMP API (`/api/v1/skills/search`), файлы скилла скачиваются с GitHub по `githubUrl`.
- Версия онлайн-скилла = commit SHA последнего изменения его папки; файлы берутся ровно из этого коммита, в `installed.json` записываются источник, автор, ссылка, коммит и sha256.
- Новинки — по запросам `watch_queries`, обновления — по смене коммита у установленных; обновление становится кандидатом и проходит тот же eval (уровень 9).
- Безопасность: только HTTPS, таймауты, лимиты на размер и число файлов, проверка путей, проверка `SKILL.md`, ничего не выполняется, отказ при другом содержимом того же коммита, имя не перезаписывает скилл из другого источника. Ключи `SKILLSMP_API_KEY` и `GITHUB_TOKEN` необязательны, хранятся в `.env`.

```bash
python3 -m agent market search weekly status report
python3 -m agent market install <имя или id>
python3 -m agent market check
```

Код: `agent/market_online.py`, `agent/market.py`; тесты: `tests/test_hw2_market_online.py`. Подробности и скриншоты: `docs/online-market/`.

## Тесты

`python3 -m unittest discover -s tests` запускает 162 теста: 79 из ДЗ 1 и 83 новых. Они не требуют сети и LLM: модель подменяется `ScriptedModel`, MCP-серверы настоящие (запускаются процессами). Что покрыто:
- скиллы, диалог и контекст, подтверждения и отказы, policy, версии A и B, снимок версий;
- usage, маскировка секретов, MCP (таймаут, ошибка, падение сервера, запрет, side effect, схема);
- доктор (проблема и нормальный случай на каждое правило);
- проверки evals, runner с resume, настоящие trials на подставной модели;
- маркет (v1→v2, без дубликатов, выключенное автообновление, битый пакет, подмена хеша, недоступный маркет, откат);
- онлайн-маркет SkillsMP на подставном HTTP-сервере: поиск, установка с закреплением коммита, обновление по новому коммиту, отказ при подмене содержимого, опасных путях, превышении лимитов, битом SKILL.md, конфликте имён, недоступном API, обход лимита raw.githubusercontent.com;
- правило решения и ветки принять / отклонить / откатить;
- веб-API.
