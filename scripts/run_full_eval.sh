#!/usr/bin/env bash
# Full live run with the real model: deps -> tests -> smoke -> A/B eval (30 trials) -> update gate (30 trials).
# Safe to re-run: evals resume and skip saved trials.
set -u
cd "$(dirname "$0")/.."
mkdir -p evals/results
LOG=evals/results/run_full_eval.log
exec > >(tee -a "$LOG") 2>&1
echo "=== start $(date -Iseconds) ==="
PY=.venv/bin/python
if [ ! -x "$PY" ]; then python3 -m venv .venv || python3 -m venv --without-pip .venv; fi
if ! "$PY" -m pip --version >/dev/null 2>&1; then
  echo "[setup] pip is missing in .venv, bootstrapping"
  "$PY" -m ensurepip --upgrade >/dev/null 2>&1 || {
    curl -sSL https://bootstrap.pypa.io/get-pip.py -o /tmp/get-pip.py && "$PY" /tmp/get-pip.py -q; }
fi
"$PY" -m pip install -q -r requirements.txt
if ! "$PY" -c "import yaml, mcp, fastapi, uvicorn"; then echo "=== DEPENDENCIES MISSING: stop ==="; exit 1; fi
echo "python: $("$PY" --version), mcp $("$PY" -c 'from importlib.metadata import version; print(version("mcp"))')"
echo "=== STAGE tests ==="
"$PY" -m unittest discover -s tests 2>&1 | tail -3
echo "=== STAGE mcp ==="
"$PY" -m agent mcp | tee /tmp/mcp_check.txt
if ! grep -q "tracker: подключён" /tmp/mcp_check.txt; then echo "=== MCP NOT CONNECTED: stop ==="; exit 1; fi
echo "=== STAGE smoke (real model, MCP) ==="
rm -f workspace/out/anna-open.json
"$PY" -m agent once "Выгрузи ID всех задач исполнителя anna со статусом open в файл out/anna-open.json (JSON-массив строк)." --mode auto
if [ ! -f workspace/out/anna-open.json ]; then echo "=== SMOKE FAILED: stop ==="; exit 1; fi
echo "smoke file: $(cat workspace/out/anna-open.json)"; rm -f workspace/out/anna-open.json
export EVAL_REASONING_EFFORT="${EVAL_REASONING_EFFORT:-medium}"
echo "=== STAGE A/B eval (reasoning $EVAL_REASONING_EFFORT) ==="
if [ -f evals/results/final-ab/config.json ]; then "$PY" -m evals run --resume evals/results/final-ab; else "$PY" -m evals run --name final-ab; fi
echo "=== STAGE update gate ==="
"$PY" scripts/reset_skills.py
"$PY" scripts/market_switch.py v2
"$PY" -m agent market check > /dev/null
"$PY" -m agent updates evaluate weekly-status-report
mkdir -p evals/update-gate && cp -r .agent_state/updates/weekly-status-report-* evals/update-gate/ 2>/dev/null
"$PY" -m agent updates history > evals/update-gate/history.json
echo "=== DONE $(date -Iseconds) ==="
