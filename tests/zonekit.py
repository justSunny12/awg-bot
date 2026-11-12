"""Подставной запуск программ зоны гостевого экземпляра (`awgbot/infra/zonexec.py`).

Исполнитель зоны настоящий — проверка «гость ли процесс» и перечня программ,
перевод отсутствия программы, срока и кода возврата в ошибки слоя; подменён
под ним только сам запуск (`zonexec._spawn`): команды копятся журналом, ответы
задаются по началу команды.

`resolver_watch` — то, что на машине делает systemd по записи файла списков
резолвера зоны (юнит наблюдения за путём и разовый перезапуск): как только
гость поставил файл на место, в каталоге состояния зоны появляется новая
отметка перезапуска с его текстом (новым файлом и подменой имени, как у юнита);
`restarts` — сколько раз резолвер перезапускался.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from typing import Any, Callable

from awgbot.common import config
from awgbot.infra import zonexec


class ZoneRuns:
    """Журнал запусков (`runs`: команда, stdin, срок) и ответы по началу команды.
    Ответ — `(код, stdout, stderr)`, исключение (`FileNotFoundError`,
    `subprocess.TimeoutExpired`) или функция `(argv, stdin) -> ответ`; команды
    без ответа — код 0 и пустой вывод."""

    def __init__(self, monkeypatch, *, guest: bool = True):
        self.runs: list[tuple[tuple[str, ...], bytes | None, Any]] = []
        self._answers: list[tuple[tuple[str, ...], Any]] = []
        monkeypatch.setattr(zonexec, "_spawn", self._spawn)
        if guest:
            monkeypatch.setattr(config, "GUEST", True)

    def on(self, prefix: tuple[str, ...], answer: Any) -> "ZoneRuns":
        self._answers.insert(0, (tuple(prefix), answer))
        return self

    def argv(self) -> list[tuple[str, ...]]:
        return [a for a, _i, _t in self.runs]

    def _spawn(self, args, *, input=None, timeout=None, **_kw):
        args = tuple(args)
        self.runs.append((args, input, timeout))
        got: Any = (0, b"", b"")
        for prefix, answer in self._answers:
            if args[:len(prefix)] == prefix:
                got = answer(args, input) if callable(answer) and not isinstance(answer, type) else answer
                break
        if isinstance(got, BaseException):
            raise got
        if isinstance(got, subprocess.CompletedProcess):
            return got
        rc, out, err = got
        return subprocess.CompletedProcess(list(args), rc, out, err)


def resolver_watch(monkeypatch, *, restarts: bool = True) -> list[str]:
    """systemd зоны: файл списков встал на место — резолвер перезапущен, отметка
    рядом. `restarts=False` — наблюдения нет (отметка не появляется никогда).
    Возвращает журнал путей, по которым был перезапуск."""
    from awgbot.infra.routing import feeds
    done: list[str] = []
    real: Callable[[str, str], None] = feeds._put_in_place

    def put(tmp: str, path: str) -> None:
        real(tmp, path)
        if restarts:
            mark = feeds.applied_path()
            os.makedirs(os.path.dirname(mark), exist_ok=True)
            shutil.copyfile(path, mark + ".new")
            os.replace(mark + ".new", mark)
            done.append(path)
    monkeypatch.setattr(feeds, "_put_in_place", put)
    return done
