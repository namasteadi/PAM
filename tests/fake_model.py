"""A tiny predictable HTTP model for tests, not a quality benchmark."""

from collections import deque
from dataclasses import dataclass
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import re
from threading import Lock, Thread


DEFAULT_CHAT = {
    "Verdict": {"useful": True, "score": 0.9, "reason": "Related test activity"},
    "SessionSummary": {"summary": "You worked on a test project.",
                       "project": "test project", "topics": ["testing"]},
    "DailyNote": {"sections": [{"project": "test project",
                                "bullets": ["Worked on tests"]}], "open_threads": []},
    "FactList": {"facts": [{"kind": "project", "subject": "test project",
                            "statement": "You work on the test project."}]},
}


def embedding(text: str) -> list[float]:
    """Hash word counts into a stable 768-dimensional, unit-length vector."""
    # Ignore the real embedding model's query/document prefixes.
    text = re.sub(r"^search_(?:document|query):\s*", "", text)
    words = re.findall(r"\w+", text.casefold()) or [""]
    vector = [0.0] * 768
    for word in words:
        slot = int.from_bytes(hashlib.sha256(word.encode()).digest()[:8], "big") % len(vector)
        vector[slot] += 1
    norm = math.sqrt(sum(value * value for value in vector))
    return [value / norm for value in vector]


@dataclass
class _ToolCall:
    name: str
    arguments: dict


class FakeModel:
    """Queue explicit chat replies for a test, and keep its received requests."""

    def __init__(self):
        self.requests: list[tuple[str, dict]] = []
        self._answers: deque[str | dict | _ToolCall] = deque()
        self._lock = Lock()
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def reply(self, status, payload):
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                try:
                    body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    status, payload = fixture.respond(self.path, body)
                except (KeyError, TypeError, ValueError) as error:
                    status, payload = 400, {"error": {"message": str(error)}}
                self.reply(status, payload)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_port}/v1"
        self._thread = Thread(target=self._server.serve_forever, daemon=True,
                              kwargs={"poll_interval": 0.05})

    def queue_chat(self, *answers: str | dict) -> None:
        """Dict replies become JSON content; strings are sent unchanged (even invalid JSON)."""
        with self._lock:
            self._answers.extend(answers)

    def queue_tool_call(self, name: str, arguments: dict) -> None:
        """Request a real tool invocation in the next chat response."""
        with self._lock:
            self._answers.append(_ToolCall(name, arguments))

    def respond(self, path: str, body: dict) -> tuple[int, dict]:
        with self._lock:
            self.requests.append((path, body))
            if path == "/v1/embeddings":
                return 200, {"data": [{"index": 0, "embedding": embedding(body["input"])}]}
            if path == "/v1/chat/completions":
                if self._answers:
                    content = self._answers.popleft()
                else:
                    schema = body.get("response_format", {}).get("json_schema", {}).get("schema", {})
                    title = schema.get("title")
                    if title and title not in DEFAULT_CHAT:
                        return 400, {"error": {"message": f"Unknown test response schema: {title}"}}
                    content = DEFAULT_CHAT[title] if title else "Stand-in answer."
                message = {"role": "assistant"}
                if isinstance(content, _ToolCall):
                    message.update(content="", tool_calls=[{
                        "id": "test-call", "type": "function",
                        "function": {"name": content.name, "arguments": json.dumps(content.arguments)},
                    }])
                    finish = "tool_calls"
                else:
                    message["content"] = content if isinstance(content, str) else json.dumps(content)
                    finish = "stop"
                return 200, {
                    "choices": [{"message": message, "finish_reason": finish}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                }
            return 404, {"error": {"message": "Unknown test endpoint"}}

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()
