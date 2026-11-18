"""Тело подставной программы: её запускает служба хоста как настоящую.

Файл программы на диске подставного корня — короткий сценарий Python (`FakeSystem.program`):
он называет каталог состояния и имя программы и зовёт `main`. Окружение у программы — то,
что дала служба хоста (своё окружение процесса теста до неё не доходит), поэтому всё, что
программе нужно знать, вшито в её файл, а не берётся из переменных.

Порядок: прочитать вход (до конца), записать строку запуска в журнал, дождаться ворот или
задержки, ответить выводом и кодом, записать строку конца.
"""
from __future__ import annotations

import base64
import importlib
import os
import signal
import sys
import time

KIT = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(KIT)))


def _stdin() -> bytes:
    try:
        if sys.stdin is None or os.isatty(0):
            return b""
        return sys.stdin.buffer.read()
    except (OSError, ValueError):
        return b""


def _open_fds() -> list[int]:
    """Открытые дескрипторы процесса программы сверх 0–2 (чужие дескрипторы службы хоста
    до программы доходить не должны)."""
    found = []
    for fd in range(3, 256):
        try:
            os.fstat(fd)
        except OSError:
            continue
        found.append(fd)
    return found


def _given_env() -> dict[str, str]:
    """Окружение, с которым программу запустили, — до правок самого интерпретатора (он
    добавляет `LC_CTYPE` при принуждении локали C, macOS — `__CF_USER_TEXT_ENCODING`)."""
    try:
        with open("/proc/self/environ", "rb") as f:
            raw = f.read()
        pairs = (item.split(b"=", 1) for item in raw.split(b"\0") if b"=" in item)
        return {k.decode("utf-8", "replace"): v.decode("utf-8", "replace") for k, v in pairs}
    except OSError:
        env = dict(os.environ)
        env.pop("__CF_USER_TEXT_ENCODING", None)
        if "LC_ALL" not in env and env.get("LC_CTYPE") in ("C.UTF-8", "C.utf8", "UTF-8"):
            env.pop("LC_CTYPE")
        return env


def main(argv: list[str]) -> None:
    state, prog, args = argv[1], argv[2], list(argv[3:])
    sys.path.insert(0, KIT)
    import rules

    data = _stdin()
    index, ans = rules.answer(state, prog, args)
    if ans.get("ignore_term"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    rules.append(state, rules.JOURNAL, {
        "prog": prog, "argv": [prog, *args], "stdin": base64.b64encode(data).decode("ascii"),
        "env": _given_env(), "cwd": os.getcwd(), "pid": os.getpid(), "rule": index,
        "fds": _open_fds(),
    })
    started = time.monotonic()
    gate = ans.get("gate")
    if ans.get("hang") or gate:
        while time.monotonic() - started < rules.HANG_CAP_S:
            if gate and rules.gate_open(state, gate):
                break
            time.sleep(0.01)
    if ans.get("delay"):
        time.sleep(float(ans["delay"]))
    out, err, code = ans.get("out", ""), ans.get("err", ""), int(ans.get("code", 0))
    if ans.get("handler"):
        sys.path.insert(0, REPO)
        module, func = ans["handler"].split(":")
        out, err, code = getattr(importlib.import_module(module), func)(args, data, ans.get("state"))
    sys.stdout.write(out)
    sys.stderr.write(err)
    sys.stdout.flush()
    sys.stderr.flush()
    rules.append(state, rules.DONE, {"prog": prog, "pid": os.getpid(), "code": code})
    sys.exit(code)
