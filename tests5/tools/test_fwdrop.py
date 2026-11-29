"""`tools/fwdrop.py` — запрет на закрытые устройства восстановленной базы у службы хоста из сценария
восстановления: адреса — поле `blocked` итога слияния, список целиком поколением после принятого; `stale` —
перечитать и повторить один раз; служба хоста ещё не слушает — ждать до срока (код 3), отказ — код 1."""
from __future__ import annotations

import json

import pytest

from awgbot.core.fw.model import DropImage
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import Applied
from tools import fwdrop

pytestmark = pytest.mark.unit


class _Fw:
    def __init__(self, gens, refuse=None):
        self.gens, self.refuse, self.puts = list(gens), list(refuse or []), []

    def drop_get(self):
        return DropImage(self.gens.pop(0), ())

    def drop_put(self, addrs, gen):
        self.puts.append((addrs, gen))
        if self.refuse:
            raise RemoteError(self.refuse.pop(0), {})
        return Applied(True, gen)


def test_blocked_addresses_come_sorted_and_without_repeats():
    raw = json.dumps({"line": "same", "blocked": ["10.8.1.9", "10.8.1.3", "10.8.1.9"]}).encode()
    assert fwdrop.blocked(raw) == ("10.8.1.3", "10.8.1.9")


@pytest.mark.parametrize("raw", [b"not json", b"[]", json.dumps({"blocked": [1]}).encode(), b"{}"])
def test_a_merge_not_in_form_is_bad(raw):
    with pytest.raises(fwdrop.Bad):
        fwdrop.blocked(raw)


def test_the_list_goes_with_the_generation_after_the_accepted():
    fw = _Fw([4])
    fwdrop.put(fw, ("10.8.1.3",))
    assert fw.puts == [(("10.8.1.3",), 5)]


def test_a_stale_generation_is_read_again_once():
    fw = _Fw([4, 6], refuse=["stale"])
    fwdrop.put(fw, ())
    assert [g for _, g in fw.puts] == [5, 7]
    with pytest.raises(RemoteError):
        fwdrop.put(_Fw([1, 2], refuse=["stale", "stale"]), ())


class _Fake:
    """Клиент провода: отказы по очереди, затем ответы по договору."""
    via = "core"

    def __init__(self, errs):
        self.errs, self.closed = list(errs), 0

    def call(self, method, params=None, **kw):
        if self.errs:
            name, why = self.errs.pop(0)
            raise RemoteError(name, {"why": why})
        return ({"gen": 0, "addrs": []} if method == "fw.drop_get" else {"changed": True, "gen": 1}), []

    def close(self):
        self.closed += 1


def _clock():
    t = [0.0]
    return (lambda: t[0]), (lambda s: t.__setitem__(0, t[0] + s))


def test_an_absent_core_is_waited_for_and_then_answers():
    client = _Fake([("unavailable", "connect"), ("unavailable", "connect")])
    now, sleep = _clock()
    assert fwdrop.run((), lambda: client, wait_s=5, sleep=sleep, now=now) == 0
    assert client.closed == 3


def test_a_core_silent_past_the_deadline_is_code_3_and_a_refusal_code_1():
    now, sleep = _clock()
    assert fwdrop.run((), lambda: _Fake([("unavailable", "connect")] * 100), wait_s=2, sleep=sleep, now=now) == 3
    assert fwdrop.run((), lambda: _Fake([("denied", "class")]), wait_s=2, sleep=sleep, now=now) == 1


def test_arguments_and_an_unreadable_merge_are_code_2(tmp_path):
    assert fwdrop.main(["--merge", str(tmp_path / "absent.json"), "--sock", "/nonexistent"]) == 2
    assert fwdrop.main(["--merge"]) == 2
