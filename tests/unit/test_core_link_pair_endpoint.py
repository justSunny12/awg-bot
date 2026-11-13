"""core: режим `set-endpoint` скрипта линка пары — в закрытом перечне `PairMode`.

Агент зовёт его, когда ядро видит вторую сторону пары с нового адреса: адрес идёт
скрипту окружением `PAIR_ENDPOINT` по форме «хост:порт», итог скрипта
`endpoint: set` приходит агенту словом `how`.

Цена ошибки: режима нет в перечне — каждый вызов агента отвергнут, и адрес второй
стороны не запоминается никогда; адрес не по форме дошёл до скрипта — строка
конфига AWG от root.
"""
from __future__ import annotations

import typing

import pytest

from awgbot.core.link import pair as P
from awgbot.core.link.model import EnvLine, PairMode, PairScript
from awgbot.core.os.host import Done
from awgbot.infra import coreclient
from awgbot.proto.errors import RemoteError
from tests.corekit import SCRIPTS
from tests.unit.test_reserve_pair_script import PID

pytestmark = pytest.mark.unit

PAIR = SCRIPTS + P.SCRIPT
ENV = {"PAIR_IF": "awgpair", "PAIR_CIDR": "10.99.98.0/30", "PAIR_PORT": "47101", "PAIR_ID": PID,
       "PAIR_ENDPOINT": "203.0.113.7:47101"}


def _env(env: dict) -> tuple[EnvLine, ...]:
    return tuple(EnvLine(k, v) for k, v in env.items())


def test_the_mode_is_in_the_closed_list():
    assert "set-endpoint" in typing.get_args(PairMode)


def test_set_endpoint_runs_the_script_with_the_address_by_the_environment(core_inproc):
    from awgbot.common import config
    core_inproc.host.on((PAIR, "--set-endpoint"), Done(0, "endpoint: set\n", ""))
    got = coreclient.link().pair_run("set-endpoint", _env(ENV))
    assert got == PairScript(True, "set", "endpoint: set", ())
    (run,) = [e for e in core_inproc.host.events if e.kind == "run" and e.argv[0] == PAIR]
    assert run.argv == (PAIR, "--set-endpoint")
    assert run.env == {**ENV, "CONF_DIR": config.AWG_DIR}


def test_a_refusal_of_the_script_comes_back_as_not_done(core_inproc):
    core_inproc.host.on((PAIR, "--set-endpoint"), Done(1, "ОШИБКА: идёт смена ключей\n", ""))
    got = coreclient.link().pair_run("set-endpoint", _env(ENV))
    assert not got.ok and "смена ключей" in got.out


@pytest.mark.parametrize("value", ["203.0.113.7:47101\nPostUp = id", "203.0.113.7", "203.0.113.7:порт"])
def test_an_address_out_of_shape_never_reaches_the_script(core_inproc, value):
    with pytest.raises(RemoteError):
        coreclient.link().pair_run("set-endpoint", _env({**ENV, "PAIR_ENDPOINT": value}))
    assert not [e for e in core_inproc.host.events if e.kind == "run"]
