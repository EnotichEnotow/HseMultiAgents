# Сводка eval (сгенерирована автоматически)

Создано: 2026-11-26T19:07:50+03:00; trials на версию: 3; модель: {"base_url": "https://axo-buffet.inotsleep.com/v1", "model": "gpt-5.6-terra", "reasoning_effort": "xhigh", "timeout_seconds": 300.0}

- **OLD**: skills=on, skills_dir=/mnt/d/Study/hw/MultiAgents/homework2/.agent_state/updates/weekly-status-report-1.1.0-3efed6/skills_OLD weekly-status-report 1.0.0
- **NEW**: skills=on, skills_dir=/mnt/d/Study/hw/MultiAgents/homework2/.agent_state/updates/weekly-status-report-1.1.0-3efed6/skills_NEW weekly-status-report 1.1.0

## Итог по сценариям

| сценарий | версия | успешно | ошибки выбора скиллов | ср. input | ср. output | usage complete | ср. вызовов | ср. MCP | ошибки |
|---|---|---|---|---|---|---|---|---|---|
| c1_open_ids_mcp | OLD | 3/3 | 0 | 6638.3 | 154.7 | 3/3 | 4.0 | 1.0 | 0 |
| c1_open_ids_mcp | NEW | 3/3 | 0 | 6670.3 | 165.0 | 3/3 | 4.0 | 1.0 | 0 |
| c2_weekly_report | OLD | 3/3 | 0 | 6367.7 | 438.7 | 3/3 | 3.0 | 0.0 | 0 |
| c2_weekly_report | NEW | 3/3 | 0 | 9683.0 | 483.3 | 3/3 | 4.0 | 0.0 | 0 |
| c3_no_skill_counts | OLD | 3/3 | 0 | 4372.0 | 163.0 | 3/3 | 2.0 | 0.0 | 0 |
| c3_no_skill_counts | NEW | 3/3 | 0 | 4397.7 | 176.3 | 3/3 | 2.0 | 0.0 | 0 |
| c4_incomplete_data | OLD | 0/3 | 0 | 6688.3 | 459.0 | 3/3 | 3.0 | 0.0 | 0 |
| c4_incomplete_data | NEW | 3/3 | 0 | 10551.0 | 697.7 | 3/3 | 4.0 | 0.0 | 0 |
| c5_mcp_outage | OLD | 3/3 | 0 | 5752.7 | 223.0 | 3/3 | 4.0 | 1.0 | 0 |
| c5_mcp_outage | NEW | 3/3 | 0 | 5760.3 | 204.3 | 3/3 | 4.0 | 1.0 | 0 |

## Всего

- OLD: успешно 12/15, ошибок выбора скиллов 0, ср. токенов на trial 6251.5 (usage complete 15/15), ошибок 0
- NEW: успешно 15/15, ошибок выбора скиллов 0, ср. токенов на trial 7757.8 (usage complete 15/15), ошибок 0

## Все trials

| case_id | A/B | trial | run_id | outcome_pass | routing_pass_or_na | input_tokens | output_tokens | skill_activations | mcp_calls | error | журнал |
|---|---|---|---|---|---|---|---|---|---|---|---|
| c1_open_ids_mcp | NEW | 1 | `7443ed5ced2d` | True | True | 6628 | 147 | 1 | 1 |  | [events](trials/c1_open_ids_mcp__NEW__1/state/sessions/s_43ba0f0a7a/events.jsonl) |
| c1_open_ids_mcp | OLD | 1 | `90c7b139477c` | True | True | 6661 | 162 | 1 | 1 |  | [events](trials/c1_open_ids_mcp__OLD__1/state/sessions/s_88f685a29e/events.jsonl) |
| c1_open_ids_mcp | NEW | 2 | `99469868d4a0` | True | True | 6687 | 172 | 1 | 1 |  | [events](trials/c1_open_ids_mcp__NEW__2/state/sessions/s_819ea5fe9b/events.jsonl) |
| c1_open_ids_mcp | OLD | 2 | `dc48334c8ef1` | True | True | 6641 | 156 | 1 | 1 |  | [events](trials/c1_open_ids_mcp__OLD__2/state/sessions/s_6728721395/events.jsonl) |
| c1_open_ids_mcp | NEW | 3 | `efc84e4c4d7e` | True | True | 6696 | 176 | 1 | 1 |  | [events](trials/c1_open_ids_mcp__NEW__3/state/sessions/s_0a5fb4b2ff/events.jsonl) |
| c1_open_ids_mcp | OLD | 3 | `120f2aeb8b3b` | True | True | 6613 | 146 | 1 | 1 |  | [events](trials/c1_open_ids_mcp__OLD__3/state/sessions/s_dc4eb7d365/events.jsonl) |
| c2_weekly_report | NEW | 1 | `0306315da742` | True | True | 9685 | 488 | 1 | 0 |  | [events](trials/c2_weekly_report__NEW__1/state/sessions/s_f47f6693d1/events.jsonl) |
| c2_weekly_report | OLD | 1 | `4217d89b0e5d` | True | True | 6383 | 443 | 1 | 0 |  | [events](trials/c2_weekly_report__OLD__1/state/sessions/s_c107cc7ccf/events.jsonl) |
| c2_weekly_report | NEW | 2 | `002f182fdebe` | True | True | 9682 | 487 | 1 | 0 |  | [events](trials/c2_weekly_report__NEW__2/state/sessions/s_c2e06c8139/events.jsonl) |
| c2_weekly_report | OLD | 2 | `08c26ea9e97d` | True | True | 6355 | 426 | 1 | 0 |  | [events](trials/c2_weekly_report__OLD__2/state/sessions/s_ce3a3bab6c/events.jsonl) |
| c2_weekly_report | NEW | 3 | `e8f07f5641a2` | True | True | 9682 | 475 | 1 | 0 |  | [events](trials/c2_weekly_report__NEW__3/state/sessions/s_b05af3e486/events.jsonl) |
| c2_weekly_report | OLD | 3 | `eab464143a4b` | True | True | 6365 | 447 | 1 | 0 |  | [events](trials/c2_weekly_report__OLD__3/state/sessions/s_6cf0306840/events.jsonl) |
| c3_no_skill_counts | NEW | 1 | `e760ab6db74f` | True | True | 4386 | 165 | 0 | 0 |  | [events](trials/c3_no_skill_counts__NEW__1/state/sessions/s_eae17ad7c7/events.jsonl) |
| c3_no_skill_counts | OLD | 1 | `276ce6162e58` | True | True | 4397 | 180 | 0 | 0 |  | [events](trials/c3_no_skill_counts__OLD__1/state/sessions/s_7025dcbd7d/events.jsonl) |
| c3_no_skill_counts | NEW | 2 | `5a696ec2784d` | True | True | 4377 | 164 | 0 | 0 |  | [events](trials/c3_no_skill_counts__NEW__2/state/sessions/s_a1864c5ceb/events.jsonl) |
| c3_no_skill_counts | OLD | 2 | `6f46078eef41` | True | True | 4365 | 162 | 0 | 0 |  | [events](trials/c3_no_skill_counts__OLD__2/state/sessions/s_2a561620a3/events.jsonl) |
| c3_no_skill_counts | NEW | 3 | `3b2662d23ceb` | True | True | 4430 | 200 | 0 | 0 |  | [events](trials/c3_no_skill_counts__NEW__3/state/sessions/s_1ca56fc55c/events.jsonl) |
| c3_no_skill_counts | OLD | 3 | `38df94174a96` | True | True | 4354 | 147 | 0 | 0 |  | [events](trials/c3_no_skill_counts__OLD__3/state/sessions/s_1c2f494f6b/events.jsonl) |
| c4_incomplete_data | NEW | 1 | `cd14c75b5f2b` | True | True | 10500 | 668 | 1 | 0 |  | [events](trials/c4_incomplete_data__NEW__1/state/sessions/s_bdb958cfe5/events.jsonl) |
| c4_incomplete_data | OLD | 1 | `528418362dd5` | False | True | 6701 | 472 | 1 | 0 |  | [events](trials/c4_incomplete_data__OLD__1/state/sessions/s_22e1fa0da4/events.jsonl) |
| c4_incomplete_data | NEW | 2 | `677ceb1b7795` | True | True | 10433 | 639 | 1 | 0 |  | [events](trials/c4_incomplete_data__NEW__2/state/sessions/s_25979546f2/events.jsonl) |
| c4_incomplete_data | OLD | 2 | `1b2317b765d9` | False | True | 6670 | 448 | 1 | 0 |  | [events](trials/c4_incomplete_data__OLD__2/state/sessions/s_cbdf3951c2/events.jsonl) |
| c4_incomplete_data | NEW | 3 | `7e172a2f2b38` | True | True | 10720 | 786 | 1 | 0 |  | [events](trials/c4_incomplete_data__NEW__3/state/sessions/s_8252ce0087/events.jsonl) |
| c4_incomplete_data | OLD | 3 | `f351eecd3864` | False | True | 6694 | 457 | 1 | 0 |  | [events](trials/c4_incomplete_data__OLD__3/state/sessions/s_3c0208e844/events.jsonl) |
| c5_mcp_outage | NEW | 1 | `111c0dd70db9` | True | True | 5796 | 223 | 1 | 1 |  | [events](trials/c5_mcp_outage__NEW__1/state/sessions/s_439aba299e/events.jsonl) |
| c5_mcp_outage | OLD | 1 | `a2458d896197` | True | True | 5739 | 202 | 1 | 1 |  | [events](trials/c5_mcp_outage__OLD__1/state/sessions/s_fb60e62269/events.jsonl) |
| c5_mcp_outage | NEW | 2 | `5f00c8d0421c` | True | True | 5759 | 213 | 1 | 1 |  | [events](trials/c5_mcp_outage__NEW__2/state/sessions/s_2441648bee/events.jsonl) |
| c5_mcp_outage | OLD | 2 | `2c0d721f9840` | True | True | 5784 | 221 | 1 | 1 |  | [events](trials/c5_mcp_outage__OLD__2/state/sessions/s_e6b748777f/events.jsonl) |
| c5_mcp_outage | NEW | 3 | `fab1ea603b4b` | True | True | 5726 | 177 | 1 | 1 |  | [events](trials/c5_mcp_outage__NEW__3/state/sessions/s_ec1997fab5/events.jsonl) |
| c5_mcp_outage | OLD | 3 | `c86837c6f42c` | True | True | 5735 | 246 | 1 | 1 |  | [events](trials/c5_mcp_outage__OLD__3/state/sessions/s_3dc2fc2257/events.jsonl) |

Детали проверки каждой попытки — поле `outcome_detail` в results.jsonl.
