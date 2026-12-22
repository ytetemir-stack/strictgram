from __future__ import annotations

import json
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

pytest_plugins = ["pytester"]


@pytest.fixture
def api(tg):
    """Call the Bot API over HTTP without any bot library."""

    def call(method, token=tg.token, **params):
        request = urllib.request.Request(
            f"{tg.url}/bot{token}/{method}",
            json.dumps(params).encode(),
            {"Content-Type": "application/json"},
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=10) as response:
                return json.load(response)["result"]
        except urllib.error.HTTPError as error:
            body = json.load(error)
            return SimpleNamespace(
                code=body["error_code"],
                text=body["description"],
                retry_after=body.get("parameters", {}).get("retry_after"),
            )

    return call


@pytest.fixture
def alice(tg):
    return tg.user("Alice", username="alice", started=True)


@pytest.fixture
def lenient(tg):
    """For tests that provoke errors on purpose."""
    tg.allow_error("")
    return tg
