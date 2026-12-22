"""Runs the bot under test: as a separate process or as a coroutine in a thread."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import tempfile
import threading
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path

SHIM = Path(__file__).parent / "_shim"


class BotProcess:
    """A bot started as its own program."""

    def __init__(
        self,
        command: Sequence[str | os.PathLike[str]],
        *,
        url: str,
        env: Mapping[str, str] | None,
        cwd: str | os.PathLike[str] | None,
        redirect: bool,
    ) -> None:
        environ = dict(os.environ)
        for name in ("NO_PROXY", "no_proxy"):  # the local server must not go through a proxy
            environ[name] = ",".join(filter(None, [environ.get(name), "127.0.0.1"]))
        environ |= {"PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", "STRICTGRAM_URL": url}
        environ |= env or {}
        if redirect:
            paths = [str(SHIM), environ.get("PYTHONPATH", "")]
            environ["PYTHONPATH"] = os.pathsep.join(filter(None, paths))
        self._output = tempfile.TemporaryFile()  # noqa: SIM115
        self._process = subprocess.Popen(
            [os.fspath(part) for part in command],
            stdin=subprocess.DEVNULL,
            stdout=self._output,
            stderr=subprocess.STDOUT,
            env=environ,
            cwd=cwd,
        )
        self._stopped = False
        self._final_output = ""

    @property
    def output(self) -> str:
        """Everything the bot printed so far."""
        if self._output.closed:
            return self._final_output
        # pread keeps the position that the process writes at.
        size = os.fstat(self._output.fileno()).st_size
        if hasattr(os, "pread"):
            data = os.pread(self._output.fileno(), size, 0)
        else:
            self._output.seek(0)
            data = self._output.read()
        return data.decode("utf-8", "replace")

    @property
    def crash(self) -> str | None:
        """Why the bot is not running, if it stopped on its own."""
        code = self._process.poll()
        if code is None or self._stopped:
            return None
        return f"the bot process exited with code {code}"

    def stop(self) -> None:
        if self.crash is None:
            self._stopped = True
        if self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(5)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait()
        self._final_output = self.output
        self._output.close()


class BotThread:
    """A bot started as a coroutine in its own event loop, in this process."""

    output = ""

    def __init__(self, main: Callable[[], Awaitable[object]]) -> None:
        self._main = main
        self._error: BaseException | None = None
        self._finished = False
        self._stopped = False
        self._ready = threading.Event()
        self._loop: asyncio.AbstractEventLoop
        self._task: asyncio.Task[None] | None
        self._thread = threading.Thread(target=self._run, name="strictgram-bot", daemon=True)
        self._thread.start()
        self._ready.wait()

    async def _run_main(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._task = asyncio.current_task()
        self._ready.set()
        await self._main()

    def _run(self) -> None:
        try:
            asyncio.run(self._run_main())
        except asyncio.CancelledError:
            pass
        except BaseException as error:
            self._error = error
        finally:
            self._finished = True

    @property
    def crash(self) -> str | None:
        if self._error is not None:
            return f"the bot stopped with {type(self._error).__name__}: {self._error}"
        if self._finished and not self._stopped:
            return "the bot function returned"
        return None

    def stop(self) -> None:
        if self.crash is None:
            self._stopped = True
        if not self._finished and self._task is not None:
            self._loop.call_soon_threadsafe(self._task.cancel)
        self._thread.join(10)
        if self._thread.is_alive():
            print("strictgram: the bot did not stop in 10 s", file=sys.stderr)
