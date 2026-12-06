"""Clean captured text before it is stored: redact secrets, drop tiny pages."""

import re

from pam import config

REDACTED = "[REDACTED]"

# Patterns for things that look like credentials. Deliberately a bit greedy:
# losing a random-looking string is cheaper than storing a real key.
SECRET_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}"),        # Anthropic / OpenAI style
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),                   # GitHub tokens
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),                 # Slack tokens
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                           # AWS access key id
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),                      # Google API key
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),  # JWT
    # key = value / key: value where the key name sounds secret
    re.compile(
        r"(?i)\b((?:api[_-]?key|secret|token|password|passwd|pwd|access[_-]?key|client[_-]?secret)"
        r"[\"']?\s*[:=]\s*[\"']?)([^\s\"']{8,})"
    ),
]


def redact_secrets(text: str) -> str:
    for pattern in SECRET_PATTERNS:
        if pattern.groups >= 2:
            text = pattern.sub(lambda m: m.group(1) + REDACTED, text)
        else:
            text = pattern.sub(REDACTED, text)
    return text


def normalize_whitespace(text: str) -> str:
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def too_short(text: str) -> bool:
    return len(text) < config.MIN_TEXT_CHARS
