"""`M`, `K`, код, точки, ящики, токены и части пакета наружу не выходят: ни в шаги агенту, ни в stdout/stderr, ни в
журнал; в сборку базы гостя и службе хоста — только то, что им нужно."""
from __future__ import annotations

import logging
from pathlib import Path

import pytest

from ._make import SEALED, button_data, code_data, given_data, make, shares_data

CASES = [("code", code_data, None), ("quorum", shares_data, None), ("button", button_data, SEALED),
         ("given", given_data, None)]


def _leaks(rig, text: str) -> list[str]:
    return [s for s in rig.secrets() if s and s in text]


@pytest.mark.parametrize(("name", "data", "line"), CASES, ids=[c[0] for c in CASES])
def test_no_secret_reaches_the_steps_or_the_output(tmp_path: Path, capsys: pytest.CaptureFixture[str],
                                                   caplog: pytest.LogCaptureFixture, name: str, data, line) -> None:
    """Цена ошибки: секрет в шаге уходит в базу агента (строка автомата, журнал переходов) и в событие; в stderr —
    в файл состояния зоны у службы хоста и в журнал юнита: аварийный код или ключ пакета читаются оттуда."""
    caplog.set_level(logging.DEBUG)
    rig = make(tmp_path)
    assert rig.run(data(), line=line) == 0, f"{name}: {rig.kinds()}"
    out = capsys.readouterr()
    steps = repr(rig.said())
    assert _leaks(rig, steps) == [], f"секрет в шагах агенту: {_leaks(rig, steps)}"
    assert _leaks(rig, out.out) == [], "секрет в stdout"
    assert _leaks(rig, out.err) == [], "секрет в stderr"
    assert _leaks(rig, caplog.text) == [], "секрет в журнале"


@pytest.mark.parametrize(("name", "data", "line"), CASES, ids=[c[0] for c in CASES])
def test_no_secret_reaches_the_host_service_calls(tmp_path: Path, name: str, data, line) -> None:
    """Цена ошибки: секрет уходит службе хоста аргументом (клон, сертификат, отметка вебхука) — он оказывается в
    журнале службы хоста и в файлах зоны вне хранилища гостя."""
    rig = make(tmp_path)
    assert rig.run(data(), line=line) == 0, f"{name}: {rig.kinds()}"
    calls = repr(rig.host.calls)
    assert _leaks(rig, calls) == [], f"секрет в вызовах службы хоста: {_leaks(rig, calls)}"


@pytest.mark.parametrize("bad", ["code", "share", "key"])
def test_no_secret_reaches_a_failure(tmp_path: Path, capsys: pytest.CaptureFixture[str], bad: str) -> None:
    """Цена ошибки: срыв по неверному входу печатает вход в stderr или в текст системы шага — неверный (а то и почти
    верный) код и точки шлюзов оказываются в журнале юнита."""
    import dataclasses

    from awgbot.agent.reserve.take.model import CodeSecret, SharesSecret

    from ._make import BOX, POINT, QBOX
    rig = make(tmp_path)
    if bad == "code":
        data = code_data(code=CodeSecret(code="DUMMY-CODE-WRNG-WRNG-WRNG-WRNG", point=POINT, box=BOX))
        extra = ["DUMMY-CODE-WRNG-WRNG-WRNG-WRNG"]
    elif bad == "share":
        pts = ((1, (b"\x41" * 17).hex()), (2, (b"\x42" * 17).hex()))
        data = dataclasses.replace(shares_data(), shares=SharesSecret(points=pts, box=(b"\x02" * 48).hex(), t=2))
        extra = [y for _, y in pts] + [(b"\x02" * 48).hex(), QBOX]
    else:
        data = given_data(k=(b"\x01" * 32).hex())
        extra = [(b"\x01" * 32).hex()]
    assert rig.run(data) == 1
    out = capsys.readouterr()
    text = repr(rig.said()) + out.out + out.err
    leaked = [s for s in rig.secrets() + extra if s in text]
    assert leaked == [], f"секрет в срыве: {leaked}"
