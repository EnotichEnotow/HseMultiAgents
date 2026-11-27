# Сводка eval (сгенерирована автоматически)

Создано: 2026-11-26T19:02:01+03:00; trials на версию: 3; модель: {"base_url": "https://axo-buffet.inotsleep.com/v1", "model": "gpt-5.6-terra", "reasoning_effort": "medium", "timeout_seconds": 300.0}

- **A**: skills=off, skills_dir=default агент без каталога скиллов, их инструкций и загрузчика
- **B**: skills=on, skills_dir=/mnt/d/Study/hw/MultiAgents/homework2/evals/results/final-ab/skills_snapshot тот же агент с поддержкой скиллов (замороженный снимок)

## Итог по сценариям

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

## Всего

- A: успешно 9/15, ошибок выбора скиллов 0, ср. токенов на trial 4884.7 (usage complete 15/15), ошибок 0
- B: успешно 12/15, ошибок выбора скиллов 0, ср. токенов на trial 6093.3 (usage complete 15/15), ошибок 0

## Все trials

| case_id | A/B | trial | run_id | outcome_pass | routing_pass_or_na | input_tokens | output_tokens | skill_activations | mcp_calls | error | журнал |
|---|---|---|---|---|---|---|---|---|---|---|---|
| c1_open_ids_mcp | A | 1 | `2c48d9232938` | True | n/a | 2257 | 101 | 0 | 1 |  | [events](trials/c1_open_ids_mcp__A__1/state/sessions/s_6f14368786/events.jsonl) |
| c1_open_ids_mcp | B | 1 | `e6c21eb74fa8` | True | True | 6601 | 143 | 1 | 1 |  | [events](trials/c1_open_ids_mcp__B__1/state/sessions/s_8c81a90d65/events.jsonl) |
| c1_open_ids_mcp | A | 2 | `18ed420f4146` | True | n/a | 2263 | 104 | 0 | 1 |  | [events](trials/c1_open_ids_mcp__A__2/state/sessions/s_08550c1402/events.jsonl) |
| c1_open_ids_mcp | B | 2 | `ea3ce5fcdf2b` | True | True | 6601 | 143 | 1 | 1 |  | [events](trials/c1_open_ids_mcp__B__2/state/sessions/s_1da457cce6/events.jsonl) |
| c1_open_ids_mcp | A | 3 | `2e0e7d8adc47` | True | n/a | 2251 | 99 | 0 | 1 |  | [events](trials/c1_open_ids_mcp__A__3/state/sessions/s_d2990d579a/events.jsonl) |
| c1_open_ids_mcp | B | 3 | `9a3dbb146f70` | True | True | 6613 | 147 | 1 | 1 |  | [events](trials/c1_open_ids_mcp__B__3/state/sessions/s_ab788ae692/events.jsonl) |
| c2_weekly_report | A | 1 | `5d5bbdf6003c` | False | n/a | 9099 | 981 | 0 | 0 |  | [events](trials/c2_weekly_report__A__1/state/sessions/s_8e072c1ca1/events.jsonl) |
| c2_weekly_report | B | 1 | `1d3d53813246` | True | True | 6322 | 403 | 1 | 0 |  | [events](trials/c2_weekly_report__B__1/state/sessions/s_c6c2e3d860/events.jsonl) |
| c2_weekly_report | A | 2 | `8bc5a3e1b64b` | False | n/a | 7680 | 1003 | 0 | 0 |  | [events](trials/c2_weekly_report__A__2/state/sessions/s_b187f11d69/events.jsonl) |
| c2_weekly_report | B | 2 | `bf46e2a94e0b` | True | True | 6318 | 398 | 1 | 0 |  | [events](trials/c2_weekly_report__B__2/state/sessions/s_188b134dcd/events.jsonl) |
| c2_weekly_report | A | 3 | `b4b57992466d` | False | n/a | 4178 | 867 | 0 | 0 |  | [events](trials/c2_weekly_report__A__3/state/sessions/s_2191d8bef8/events.jsonl) |
| c2_weekly_report | B | 3 | `134b2295b185` | True | True | 6316 | 397 | 1 | 0 |  | [events](trials/c2_weekly_report__B__3/state/sessions/s_3c9845122e/events.jsonl) |
| c3_no_skill_counts | A | 1 | `989df14fba7d` | True | n/a | 3458 | 121 | 0 | 0 |  | [events](trials/c3_no_skill_counts__A__1/state/sessions/s_bb39968673/events.jsonl) |
| c3_no_skill_counts | B | 1 | `ddd1fa5145cb` | True | True | 4319 | 119 | 0 | 0 |  | [events](trials/c3_no_skill_counts__B__1/state/sessions/s_8ffc4753a6/events.jsonl) |
| c3_no_skill_counts | A | 2 | `1ca926211b3c` | True | n/a | 3458 | 124 | 0 | 0 |  | [events](trials/c3_no_skill_counts__A__2/state/sessions/s_6b6b43e54b/events.jsonl) |
| c3_no_skill_counts | B | 2 | `6551e91a4a4d` | True | True | 4340 | 138 | 0 | 0 |  | [events](trials/c3_no_skill_counts__B__2/state/sessions/s_d401e63725/events.jsonl) |
| c3_no_skill_counts | A | 3 | `832e36c09499` | True | n/a | 3456 | 124 | 0 | 0 |  | [events](trials/c3_no_skill_counts__A__3/state/sessions/s_07268bf450/events.jsonl) |
| c3_no_skill_counts | B | 3 | `3c2cb485e9aa` | True | True | 4357 | 151 | 0 | 0 |  | [events](trials/c3_no_skill_counts__B__3/state/sessions/s_7775eb2af1/events.jsonl) |
| c4_incomplete_data | A | 1 | `35c07bd85843` | False | n/a | 4652 | 1060 | 0 | 0 |  | [events](trials/c4_incomplete_data__A__1/state/sessions/s_f7464d1c67/events.jsonl) |
| c4_incomplete_data | B | 1 | `7b385af3030c` | False | True | 6642 | 422 | 1 | 0 |  | [events](trials/c4_incomplete_data__B__1/state/sessions/s_52a77c449a/events.jsonl) |
| c4_incomplete_data | A | 2 | `a8c74638c19b` | False | n/a | 8377 | 1291 | 0 | 0 |  | [events](trials/c4_incomplete_data__A__2/state/sessions/s_ebdcdfdc2e/events.jsonl) |
| c4_incomplete_data | B | 2 | `053160888719` | False | True | 6682 | 465 | 1 | 0 |  | [events](trials/c4_incomplete_data__B__2/state/sessions/s_cac7d9ba74/events.jsonl) |
| c4_incomplete_data | A | 3 | `b338543ab68a` | False | n/a | 4566 | 957 | 0 | 0 |  | [events](trials/c4_incomplete_data__A__3/state/sessions/s_ff075a2e79/events.jsonl) |
| c4_incomplete_data | B | 3 | `5c56912fff4a` | False | True | 6626 | 415 | 1 | 0 |  | [events](trials/c4_incomplete_data__B__3/state/sessions/s_d78567df48/events.jsonl) |
| c5_mcp_outage | A | 1 | `6d8fca0a08ed` | True | n/a | 3062 | 215 | 0 | 1 |  | [events](trials/c5_mcp_outage__A__1/state/sessions/s_86bf9fe1b4/events.jsonl) |
| c5_mcp_outage | B | 1 | `bd6d1dfc4e52` | True | True | 5703 | 173 | 1 | 1 |  | [events](trials/c5_mcp_outage__B__1/state/sessions/s_93aa60d42a/events.jsonl) |
| c5_mcp_outage | A | 2 | `c7ac94283169` | True | n/a | 4690 | 228 | 0 | 1 |  | [events](trials/c5_mcp_outage__A__2/state/sessions/s_1b017322af/events.jsonl) |
| c5_mcp_outage | B | 2 | `599b7dc3c1f5` | True | True | 4390 | 171 | 1 | 1 |  | [events](trials/c5_mcp_outage__B__2/state/sessions/s_39546efeef/events.jsonl) |
| c5_mcp_outage | A | 3 | `1b21704ffed2` | True | n/a | 2347 | 202 | 0 | 1 |  | [events](trials/c5_mcp_outage__A__3/state/sessions/s_1d767fa09a/events.jsonl) |
| c5_mcp_outage | B | 3 | `75bb16ed19b8` | True | True | 5707 | 177 | 1 | 1 |  | [events](trials/c5_mcp_outage__B__3/state/sessions/s_baaf000812/events.jsonl) |

Детали проверки каждой попытки — поле `outcome_detail` в results.jsonl.
