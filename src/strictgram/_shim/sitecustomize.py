"""Sends requests for api.telegram.org to the local server.

Python imports this module at startup because strictgram puts its directory first in
PYTHONPATH of the bot process. It patches HTTP clients right after the bot imports
them, so the bot needs no changes. It must work without strictgram being installed
in the bot's environment and must not import anything heavy.
"""

import importlib.abc
import importlib.util
import os
import sys

HOSTS = ("https://api.telegram.org", "http://api.telegram.org")
BASE = os.environ.get("STRICTGRAM_URL", "")


def local(url):
    """Replace the host, keep the path."""
    text = str(url)
    for host in HOSTS:
        if text.startswith(host + "/"):
            return BASE + text[len(host) :]
    return None


def patch_httpx(httpx):  # python-telegram-bot, and any code that uses httpx
    def redirect(request):
        url = local(request.url)
        if url is not None:
            request.url = httpx.URL(url)
            request.headers["Host"] = request.url.netloc.decode("ascii")

    send, async_send = httpx.Client.send, httpx.AsyncClient.send

    def patched_send(self, request, *args, **kwargs):
        redirect(request)
        return send(self, request, *args, **kwargs)

    async def patched_async_send(self, request, *args, **kwargs):
        redirect(request)
        return await async_send(self, request, *args, **kwargs)

    httpx.Client.send = patched_send
    httpx.AsyncClient.send = patched_async_send


def patch_aiohttp(aiohttp):  # aiogram and the asynchronous pyTelegramBotAPI
    request = aiohttp.ClientSession._request

    async def patched(self, method, url, *args, **kwargs):
        return await request(self, method, local(url) or url, *args, **kwargs)

    aiohttp.ClientSession._request = patched


def patch_requests(requests):  # pyTelegramBotAPI
    request = requests.Session.request

    def patched(self, method, url, *args, **kwargs):
        return request(self, method, local(url) or url, *args, **kwargs)

    requests.Session.request = patched


PATCHES = {"httpx": patch_httpx, "aiohttp": patch_aiohttp, "requests": patch_requests}


class Finder(importlib.abc.MetaPathFinder):
    """Runs a patch as soon as its module is loaded."""

    def find_spec(self, name, path=None, target=None):
        patch = PATCHES.pop(name, None)
        if patch is None:
            return None
        spec = importlib.util.find_spec(name)
        if spec is None or spec.loader is None:
            return None
        execute = spec.loader.exec_module

        def exec_module(module):
            execute(module)
            patch(module)

        spec.loader.exec_module = exec_module
        return spec


def run_next_sitecustomize():
    """Our file hides the environment's own sitecustomize, so load that one too."""
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [item for item in sys.path if os.path.abspath(item or ".") != here]
    this = sys.modules.pop("sitecustomize", None)
    try:
        import sitecustomize  # noqa: F401
    except ImportError:
        if this is not None:
            sys.modules["sitecustomize"] = this


if BASE:
    sys.meta_path.insert(0, Finder())
run_next_sitecustomize()
