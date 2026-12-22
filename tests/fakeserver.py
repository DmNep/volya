"""Подставной HTTP-сервер: отдаёт заранее заготовленные SSE-ответы (Anthropic и OpenAI) без сети и моделей."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


# --- построители событий --------------------------------------------------

def anthropic_text(text, tin=10, tout=5, pieces=None, thinking=""):
    ev = [{"type": "message_start", "message": {"usage": {"input_tokens": tin}}}]
    if thinking:
        ev += [{"type": "content_block_start", "index": 0, "content_block": {"type": "thinking"}},
               {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": thinking}},
               {"type": "content_block_stop", "index": 0}]
    ev.append({"type": "content_block_start", "index": 0, "content_block": {"type": "text"}})
    for p in pieces or [text]:
        ev.append({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": p}})
    ev += [{"type": "content_block_stop", "index": 0},
           {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": tout}}]
    return ev


def anthropic_tool(name, args_json, tid="toolu_1", text="", tin=10, tout=5):
    ev = [{"type": "message_start", "message": {"usage": {"input_tokens": tin}}}]
    idx = 0
    if text:
        ev += [{"type": "content_block_start", "index": 0, "content_block": {"type": "text"}},
               {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
               {"type": "content_block_stop", "index": 0}]
        idx = 1
    ev.append({"type": "content_block_start", "index": idx,
               "content_block": {"type": "tool_use", "id": tid, "name": name, "input": {}}})
    mid = len(args_json) // 2
    for piece in (args_json[:mid], args_json[mid:]):
        ev.append({"type": "content_block_delta", "index": idx,
                   "delta": {"type": "input_json_delta", "partial_json": piece}})
    ev += [{"type": "content_block_stop", "index": idx},
           {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": tout}}]
    return ev


def openai_text(text, reasoning="", usage=(10, 5), timings=None):
    ev = []
    if reasoning:
        ev.append({"choices": [{"delta": {"reasoning_content": reasoning}}]})
    ev.append({"choices": [{"delta": {"content": text}}]})
    ev.append({"choices": [{"delta": {}, "finish_reason": "stop"}]})
    if usage:
        chunk = {"choices": [], "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1]}}
        if timings:
            chunk["timings"] = timings
        ev.append(chunk)
    return ev


def openai_tool(name, args_json, cid="call_1", usage=(10, 5), reasoning=""):
    mid = len(args_json) // 2
    ev = []
    if reasoning:
        ev.append({"choices": [{"delta": {"reasoning_content": reasoning}}]})
    ev += [{"choices": [{"delta": {"tool_calls": [{"index": 0, "id": cid, "function": {"name": name, "arguments": args_json[:mid]}}]}}]},
           {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": args_json[mid:]}}]}}]},
           {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}]
    if usage:
        ev.append({"choices": [], "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1]}})
    return ev


# --- сервер ---------------------------------------------------------------

class FakeServer:
    def __init__(self, models=("fake-model",)):
        self.replies = []        # события SSE или ("error", status, text)
        self.requests = []       # (путь, тело-словарь)
        self.models = list(models)
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path.endswith("/models"):
                    body = json.dumps({"data": [m if isinstance(m, dict) else {"id": m} for m in outer.models]}).encode()
                    self.send_response(200)
                    self.send_header("content-type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def do_POST(self):
                n = int(self.headers.get("content-length", 0))
                body = json.loads(self.rfile.read(n) or b"{}")
                outer.requests.append((self.path, body, dict(self.headers)))
                reply = outer.replies.pop(0) if outer.replies else ("error", 500, "no scripted reply")
                if isinstance(reply, tuple) and reply[0] == "drop":
                    # обещаем больше байт, чем отдаём, и закрываем соединение: клиент видит IncompleteRead
                    data = b"".join(b"data: " + json.dumps(e).encode() + b"\n\n" for e in reply[1])
                    self.send_response(200)
                    self.send_header("content-type", "text/event-stream")
                    self.send_header("content-length", str(len(data) + 500))
                    self.end_headers()
                    self.wfile.write(data)
                    self.wfile.flush()
                    self.close_connection = True
                    return
                if isinstance(reply, tuple):
                    self.send_response(reply[1])
                    self.end_headers()
                    self.wfile.write(reply[2].encode())
                    return
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                try:
                    for ev in reply:
                        self.wfile.write(b"event: x\ndata: " + json.dumps(ev).encode() + b"\n\n")
                    if "chat/completions" in self.path:
                        self.wfile.write(b"data: [DONE]\n\n")
                except (ConnectionResetError, BrokenPipeError):
                    pass                     # клиент оборвал поток (нажата клавиша) - это нормально

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
