"""Tiny fake OpenAI-compatible server (Chat Completions) for offline smoke tests.

    python3 scripts/fake_openai_server.py &          # listens on 127.0.0.1:18080
    OPENAI_BASE_URL=http://127.0.0.1:18080/v1 OPENAI_MODEL=fake OPENAI_API_KEY=x  (in .env)

It replays a fixed tool-calling script for the "anna / out/" request and answers
other messages with text. Only for checking the HTTP path, CLI and UI without a
real LLM; it is NOT used in evals.
"""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
def tc(i, _n, **a): return {"id": i, "type": "function", "function": {"name": _n, "arguments": json.dumps(a, ensure_ascii=False)}}
class H(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        msgs = body["messages"]; names = [t["function"]["name"] for t in body.get("tools", [])]
        last_user = max(i for i, m in enumerate(msgs) if m["role"] == "user")
        done = [m for m in msgs[last_user:] if m["role"] == "tool"]
        q = msgs[last_user]["content"]
        if "anna" in q and "out/" in q:
            plan = [tc("a1","load_skill",name="export-task-ids"), tc("a2","mcp__tracker__list_tasks",status="open",assignee="anna"),
                    tc("a3","write_file",path="out/anna-open.json",content='["T1", "T5"]'), tc("a4","read_file",path="out/anna-open.json")]
            final = "Сохранил 2 ID в out/anna-open.json: T1, T5."
        else:
            plan = []; final = "Это задачи T1 (срок 18.11) и T5 (срок 28.11)."
        if len(done) < len(plan):
            msg = {"role": "assistant", "content": None, "tool_calls": [plan[len(done)]]}
        else:
            msg = {"role": "assistant", "content": final}
        out = {"choices": [{"message": msg}], "usage": {"prompt_tokens": 1000 + 100*len(done), "completion_tokens": 40,
               "prompt_tokens_details": {"cached_tokens": 512}}}
        data = json.dumps(out).encode(); self.send_response(200); self.send_header("Content-Type","application/json")
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    def log_message(self, *a): pass
HTTPServer(("127.0.0.1", 18080), H).serve_forever()
