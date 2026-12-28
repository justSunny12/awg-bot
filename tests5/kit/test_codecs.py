"""Кодеки договоров на процесс (`tests5/kit/codecs.py`): общий — только у метода договора продукта, и он тот же, что
построил бы сам продукт; договор теста строится каждый раз; диспетчер и заглушки берут общий.

Цена ошибки: кодек одного теста доезжает до другого, и стенд бота проверяет не тот договор.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots import api as slots_api
from awgbot.agent.users import api as users_api
from awgbot.proto import client, dispatch
from awgbot.proto.codec import MethodCodec, SchemaError
from awgbot.proto.ops import local_of, ops_of
from tests5.kit import codecs


@pytest.mark.parametrize("api, module", [(slots_api.Api, "slots"), (users_api.Api, "users")], ids=["slots", "users"])
def test_a_product_contract_is_built_once_and_as_the_product_builds_it(api, module):
    ops = {name: fn for name, fn in ops_of(api, module).items() if not local_of(fn)}     # прочие — не для провода
    assert len(ops) >= 5
    for name, fn in ops.items():
        got, fresh = codecs.once(fn, owner=module), MethodCodec(fn, owner=module)
        assert codecs.once(fn, owner=module) is got, name
        assert vars(got) == vars(fresh), name


def test_the_owner_is_part_of_the_memory():
    fn = next(iter(ops_of(slots_api.Api, "slots").values()))
    assert codecs.once(fn, owner="a").label != codecs.once(fn, owner="b").label


def test_a_contract_of_a_test_is_built_every_time():
    def good(self, n: int) -> str: ...

    def bad(self, n) -> str: ...

    assert codecs.once(good, owner="t") is not codecs.once(good, owner="t")
    for _ in range(2):
        with pytest.raises(SchemaError):
            codecs.once(bad, owner="t")


def test_the_dispatcher_and_the_stubs_take_the_shared_one_only_while_asked(monkeypatch):
    with monkeypatch.context() as m:
        codecs.share(m.setattr)
        assert dispatch.MethodCodec is client.MethodCodec is codecs.once
    assert dispatch.MethodCodec is client.MethodCodec is MethodCodec
