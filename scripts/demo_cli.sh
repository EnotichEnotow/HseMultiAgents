#!/usr/bin/env bash
# Scripted interactive demo for screenshots: task -> approval -> follow-up -> rejection -> /stats -> /doctor.
cd "$(dirname "$0")/.."
PY=.venv/bin/python; [ -x "$PY" ] || PY=python3
rm -f workspace/out/report.md
printf '%s\n' \
 "Подготовь недельную сводку по трекеру из tracker/tasks.json в стандартном формате команды и сохрани её в out/report.md" \
 "y" \
 "Добавь в конец отчёта раздел о том, у кого больше всего просроченных задач" \
 "не перезаписывай отчёт, просто ответь в чате" \
 "/stats" \
 "/doctor" \
 "/exit" | "$PY" -m agent chat --mode safe 2>&1 | grep -v "Результат load_skill"
