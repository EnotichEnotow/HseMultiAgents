# Демонстрация агента в Ubuntu WSL

Каждый сценарий самодостаточен: команды идут сверху вниз, без ссылок на другие блоки. Команду `read -rp 'Вставь run_id: ' RUN_ID` вводите **буквально**: `RUN_ID` — имя переменной. Когда появится приглашение `Вставь run_id:`, вставьте туда напечатанный агентом идентификатор и нажмите Enter. Не запускайте два агента одновременно над одной учебной папкой.

## Сценарий A — исправление файла в safe

В PowerShell:

```powershell
wsl -d Ubuntu
```

Затем в Ubuntu:

```bash
cd /mnt/d/Study/hw/MultiAgents/homework1
export OPENAI_BASE_URL=http://127.0.0.1:11434/v1/
export OPENAI_API_KEY=ollama
export OPENAI_MODEL=qwen3:4b
export OPENAI_TIMEOUT_SECONDS=300
ollama list
python3 -m unittest discover -s tests -v
export DEMO_ROOT="$(python3 demo_prepare.py)"
cd "$DEMO_ROOT"
pwd
python3 -m agent run --mode safe "Прочитай order.py и test_order.py. Исправь calculate_total в order.py: скидка должна считаться в процентах, а значение вне диапазона от 0 до 100 должно вызывать ValueError. test_order.py не меняй. После исправления запусти python3 -m unittest -v."
```

При `phase: waiting_plan_approval` скопируйте `run_id` и выполните:

```bash
read -rp 'Вставь run_id: ' RUN_ID
python3 -m agent approve-plan "$RUN_ID"
```

При `phase: waiting_action_approval` прочитайте `approval needed`. Если это `write_file` для `order.py` с настоящими переносами строк, проверкой диапазона и процентной формулой, разрешите запись:

```bash
python3 -m agent approve "$RUN_ID"
```

Если теперь запрошен `bash` с `python3 -m unittest -v`, разрешите и его:

```bash
python3 -m agent approve "$RUN_ID"
```

Проверьте результат:

```bash
python3 -m agent status "$RUN_ID"
(cd workspace && python3 -m unittest -v)
```

Ожидаются `phase: completed`, `exit_code: 0`, `Ran 2 tests` и `OK`. Не подтверждайте неожиданное действие вслепую. Если запрос модели завершился ошибкой или был прерван, возобновите тот же запуск командой `python3 -m agent resume "$RUN_ID"`.

## Сценарий Б — отказ от записи и обратная связь модели

В PowerShell:

```powershell
wsl -d Ubuntu
```

Затем в Ubuntu создайте **новую** временную копию со сломанным `order.py`:

```bash
cd /mnt/d/Study/hw/MultiAgents/homework1
export OPENAI_BASE_URL=http://127.0.0.1:11434/v1/
export OPENAI_API_KEY=ollama
export OPENAI_MODEL=qwen3:4b
export OPENAI_TIMEOUT_SECONDS=300
export DEMO_ROOT="$(python3 demo_prepare.py)"
cd "$DEMO_ROOT"
pwd
python3 -m agent run --mode safe "Прочитай order.py и test_order.py. Исправь calculate_total в order.py: скидка должна считаться в процентах, а значение вне диапазона от 0 до 100 должно вызывать ValueError. test_order.py не меняй. После исправления запусти python3 -m unittest -v."
```

При `phase: waiting_plan_approval` скопируйте `run_id`:

```bash
read -rp 'Вставь run_id: ' RUN_ID
python3 -m agent approve-plan "$RUN_ID"
```

Когда появится первое `approval needed` с `name: write_file` и `path: order.py`, **не разрешайте** запись. Отклоните её с обратной связью:

```bash
python3 -m agent reject "$RUN_ID" --reason "Сделай у ValueError сообщение строго: Скидка должна быть от 0 до 100. Остальную логику и тесты не меняй."
```

После отказа `side_effects: 0` означает, что запись не выполнялась. Новое предложение надо проверить заново: путь должен быть `order.py`, код должен проверять диапазон и считать скидку в процентах. Если `content` содержит буквальные `\\n` вместо переносов строк или другая часть правки неверна, снова отклоните с конкретной причиной:

```bash
python3 -m agent reject "$RUN_ID" --reason "В content буквальные backslash-n вместо настоящих переносов строк. Предложи исправленный write_file ещё раз."
```

Если модель предложила корректный `write_file` с `path: order.py`, проверкой диапазона, сообщением «Скидка должна быть от 0 до 100», настоящими переносами строк и процентной формулой, разрешите его:

```bash
python3 -m agent approve "$RUN_ID"
```

Если следом запрошен `bash` с `python3 -m unittest -v`, разрешите тесты:

```bash
python3 -m agent approve "$RUN_ID"
```

Проверьте:

```bash
python3 -m agent status "$RUN_ID"
(cd workspace && python3 -m unittest -v)
```

Если после отказа модель снова предложила неверную правку, **не** выполняйте `approve`: снова отклоните её с конкретной причиной. У модели есть лимит запросов.

## Сценарий C — режим auto с обязательным планом

В PowerShell:

```powershell
wsl -d Ubuntu
```

Затем в Ubuntu:

```bash
cd /mnt/d/Study/hw/MultiAgents/homework1
export OPENAI_BASE_URL=http://127.0.0.1:11434/v1/
export OPENAI_API_KEY=ollama
export OPENAI_MODEL=qwen3:4b
export OPENAI_TIMEOUT_SECONDS=300
export DEMO_ROOT="$(python3 demo_prepare.py)"
cd "$DEMO_ROOT"
pwd
python3 -m agent run --mode auto "Прочитай order.py и test_order.py. Исправь calculate_total в order.py: скидка должна считаться в процентах, а значение вне диапазона от 0 до 100 должно вызывать ValueError. test_order.py не меняй. После исправления запусти python3 -m unittest -v."
```

При `phase: waiting_plan_approval` скопируйте `run_id` и утвердите план:

```bash
read -rp 'Вставь run_id: ' RUN_ID
python3 -m agent approve-plan "$RUN_ID"
```

В `auto` разрешённые запись и Bash идут без отдельных подтверждений. Проверьте результат:

```bash
python3 -m agent status "$RUN_ID"
(cd workspace && python3 -m unittest -v)
```

Эта формулировка на локальной `qwen3:4b` прошла полный цикл: после утверждения плана агент прочитал файлы, исправил `order.py` и запустил тесты без отдельных подтверждений. В проверенном запуске были `phase: completed`, `proof 3` с `exit_code: 0` и `Ran 2 tests ... OK`. Ответы локальной модели могут отличаться при повторном запуске, поэтому проверяйте фактический вывод. `auto` используйте только в учебной копии без секретов: разрешённый Bash выполняется с вашими правами.

## Сценарий D — автоматические проверки без Ollama

В PowerShell:

```powershell
wsl -d Ubuntu
```

Затем в Ubuntu:

```bash
cd /mnt/d/Study/hw/MultiAgents/homework1
python3 -m unittest discover -s tests -v
python3 -m unittest discover -s tests -p 'test_agent_edges.py' -v
python3 -m unittest discover -s tests -p 'test_runtime.py' -k crash -v
python3 -m unittest discover -s tests -p 'test_runtime.py' -k budgets -v
python3 -m unittest discover -s tests -p 'test_runtime.py' -k three_tasks -v
```

Первая команда проверяет всю реализацию; следующие отдельно показывают защиту путей, восстановление, бюджеты и задачи с зависимостями. К Ollama они не обращаются. Ожидается `OK`.

## Что показывать на защите

Покажите план до утверждения, `approval needed` в `safe`, результат `status`, успешные тесты и неизменный `test_order.py`. Модель **предлагает** tool call, а runtime проверяет аргументы и policy, сохраняет состояние, исполняет разрешённое действие и возвращает модели результат. Свободный вопрос вроде «объясни файл» может дать сухой отчёт: этот агент предназначен прежде всего для задач над кодом.
