"""Exercise PAM's actual OpenAI-compatible client against a local stand-in."""

import json
import math
import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from pam import config, llm, models
from pam.judge import Verdict
from pam.memory import DailyNote, FactList, SessionSummary


def test_embeddings_are_deterministic_and_overlap(fake_model):
    first = models.embed("test-embed", "postgres vector indexes")
    second = models.embed("test-embed", "postgres vector indexes")
    related = models.embed("test-embed", "vector indexes queries")
    unrelated = models.embed("test-embed", "marathon training")
    empty = models.embed("test-embed", "")
    assert first == second
    assert all(len(vector) == 768 for vector in (first, related, unrelated, empty))
    assert math.isclose(sum(x * x for x in first), 1.0)
    assert sum(a * b for a, b in zip(first, related)) > sum(
        a * b for a, b in zip(first, unrelated)
    )
    assert sum(x * x for x in empty) > 0


@pytest.mark.parametrize("schema", [Verdict, SessionSummary, DailyNote, FactList])
def test_default_structured_responses(fake_model, monkeypatch, schema):
    monkeypatch.setattr(config, "USAGE_LOG", False)
    result, elapsed = llm.ask("system", "sample text", schema)
    assert isinstance(result, schema)
    assert elapsed >= 0
    body = fake_model.requests[-1][1]
    assert body["response_format"]["json_schema"]["schema"]["title"] == schema.__name__


def test_ask_retries_bad_json(fake_model, monkeypatch):
    monkeypatch.setattr(config, "USAGE_LOG", False)
    expected = {"useful": True, "score": 0.91, "reason": "Same project"}
    fake_model.queue_chat("not json", expected)
    result, _ = llm.ask("system", "question", Verdict)
    assert result.model_dump() == expected
    assert [body["temperature"] for _, body in fake_model.requests] == [0, 0.3]


def test_ask_rejects_two_bad_answers(fake_model, monkeypatch):
    monkeypatch.setattr(config, "USAGE_LOG", False)
    fake_model.queue_chat("not json", {"useful": True, "score": 2, "reason": "invalid"})
    with pytest.raises(ValidationError):
        llm.ask("system", "question", Verdict)
    assert len(fake_model.requests) == 2


def test_ask_good_answer_only_calls_once(fake_model, monkeypatch):
    monkeypatch.setattr(config, "USAGE_LOG", False)
    expected = {"useful": False, "score": 0.1, "reason": "Different project"}
    fake_model.queue_chat(expected)
    result, _ = llm.ask("system", "question", Verdict)
    assert result.model_dump() == expected
    assert len(fake_model.requests) == 1


def test_fake_model_config_is_loopback(fake_model):
    assert config.LLM_BACKEND == "openai"
    assert config.LLM_BASE_URL.startswith("http://127.0.0.1:")
    assert config.LLM_BASE_URL.endswith("/v1")
    assert config.LLM_API_KEY == "test-key"
    assert os.environ["PAM_LLM_BASE_URL"] == config.LLM_BASE_URL
    assert os.environ["ALL_PROXY"] == os.environ["all_proxy"] == ""


def test_dotenv_cannot_select_a_remote_model_for_legacy_tests(tmp_path):
    env_file = (
        "PAM_LLM_BACKEND=openai\n"
        "PAM_LLM_BASE_URL=https://example.invalid/v1\n"
        "PAM_LLM_API_KEY=not-a-real-key\n"
        "OLLAMA_HOST=https://example.invalid\n"
    )
    (tmp_path / ".env").write_text(env_file)
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "pam.env").write_text(env_file)
    env = {key: value for key, value in os.environ.items()
           if not key.startswith("PAM_") and key != "OLLAMA_HOST"}
    env.update(PAM_CONFIG_DIR=str(config_dir), PYTHONPATH=str(Path(__file__).resolve().parents[1]),
               ALL_PROXY="socks5://example.invalid:1080")
    probe = (
        "import json; import tests.conftest; from pam import config; "
        "print(json.dumps([config.LLM_BACKEND, config.LLM_BASE_URL, "
        "config.LLM_API_KEY, config.OLLAMA_HOST, __import__('os').environ['ALL_PROXY']]))"
    )
    proc = subprocess.run([sys.executable, "-c", probe], cwd=tmp_path, env=env,
                          capture_output=True, text=True, check=True)
    assert json.loads(proc.stdout) == [
        "ollama", "http://127.0.0.1:1234/v1", "test-key", "http://127.0.0.1:11434", ""
    ]
