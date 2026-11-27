@echo off
wsl -d Ubuntu --cd "D:\Study\hw\MultiAgents\homework2" -- bash scripts/run_full_eval.sh
echo.
echo Finished. Log: evals\results\run_full_eval.log
pause
