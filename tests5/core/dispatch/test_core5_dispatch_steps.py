"""Шаги жизни собранной службы хоста: отказ шага одного модуля не отменяет шаги остальных, первый
отказ поднимается, когда отработали все (остановка — в обратном порядке модулей).

Цена ошибки: модуль, чей такт отказал, оставлял бы без сверки все модули после него; остановка,
вставшая на первом отказе, теряла бы наученное остальными.
"""
from __future__ import annotations

import pytest

from awgbot.core import dispatch
from awgbot.core.files import api as files_api
from awgbot.core.job import api as job_api
from awgbot.core.os.base import Built


def _bare(api: type) -> object:
    """Исполнитель по договору без тел: шагам жизни операции не нужны."""
    return type("Bare", (api,), {})()


class First(Exception):
    pass


class Second(Exception):
    pass


def _core(calls: list[str]) -> dispatch.Core:
    def step(name: str, error: type[Exception] | None):
        def run() -> None:
            calls.append(name)
            if error is not None:
                raise error(name)
        return run
    job = Built("job", job_api.Api, _bare(job_api.Api), job_api.SERVED, check=step("job.check", First),
                stop=step("job.stop", None))
    files = Built("files", files_api.Api, _bare(files_api.Api), files_api.SERVED, check=step("files.check", Second),
                  stop=step("files.stop", First))
    return dispatch.assemble([job, files], role="server")


def test_a_refused_tick_of_one_module_lets_the_next_run_and_the_first_refusal_is_raised():
    calls: list[str] = []
    with pytest.raises(First):
        _core(calls).check()
    assert calls == ["job.check", "files.check"]


def test_a_refused_stop_lets_the_earlier_module_stop_and_is_raised():
    calls: list[str] = []
    with pytest.raises(First):
        _core(calls).stop()
    assert calls == ["files.stop", "job.stop"]
