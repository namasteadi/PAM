"""Send an event to the running PAM server, so the agent loop sees it too."""

import json
import urllib.request

from pam import config


def post_event(event: dict, timeout: float = 30) -> dict:
    req = urllib.request.Request(
        f"http://{config.HOST}:{config.PORT}/events",
        data=json.dumps(event, default=str).encode(),
        headers={"Content-Type": "application/json", "X-PAM-Token": config.api_token()},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())
