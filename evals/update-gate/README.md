# Сравнение обновления скилла (уровень 9)

Сюда копируется папка `.agent_state/updates/<update_id>/` после
`python3 -m agent updates evaluate weekly-status-report`:

- `decision.json` — правило, результаты R1/R2/R3, причина, accepted;
- `versions/OLD`, `versions/NEW` — обе версии скилла;
- `eval/` — results.jsonl, summary.md и журналы всех 30 trials (OLD/NEW).
