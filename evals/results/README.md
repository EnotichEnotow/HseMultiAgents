# Результаты прогонов

Каждый прогон `python3 -m evals run --name <имя>` создаёт здесь папку `<имя>/`:

- `config.json` — модель, версии, конфигурации A/B, список сценариев;
- `results.jsonl` — одна строка на trial (`case_id, version, trial, run_id, outcome_pass, routing_pass_or_na,
  input_tokens, output_tokens, skill_activations, mcp_calls, error, events_path, …`);
- `summary.md` / `summary.json` — автоматическая сводка со ссылками на журнал каждого trial;
- `trials/<case>__<A|B>__<n>/` — workspace после попытки и `state/sessions/<sid>/events.jsonl`;
- `skills_snapshot/` — замороженные скиллы версии B.
