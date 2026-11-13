"""Слова отказов SSH-доступа шлюза у бота — те же байты, что у прежней обёртки (domain/gwssh.py).

Таблица на образцах: каждый код (операция договора шлюза, причина) из `bot/texts/refusals/gw.py`
прогоняется через прежнюю обёртку (смена порта, проверка порта, адреса, фильтр) над модулем,
который отказывает этим кодом, — её слова и слова бота совпадают, в том числе в HTML-строке
итога (`error_html`: адрес IPv6 — моноширинным, экранирован один раз) и во всплывашке. Чужой
владелец конфига — не слова, а отказ с полями экрана у обеих сторон.

Цена ошибки: администратор шлюза, перешедший на раздел над агентом, слышит не то, что слышал
вчера, — или «внутреннюю ошибку» вместо причины; адрес, экранированный дважды, — `&lt;code&gt;`
в чате.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from awgbot.bot import errors
from awgbot.bot.agent.refusal import tag
from awgbot.bot.texts import refusals
from awgbot.bot.texts.refusals import gw as gw_words
from awgbot.domain.gwssh import GwSshMixin, SshOwnerRefusal
from awgbot.domain.services.types import ServiceError
from awgbot.proto.errors import ApiError, RemoteError

pytestmark = pytest.mark.unit

PORT = 2222
DATA = {
    "bad_port": {}, "sshd": {"detail": "sshd -t: Bad configuration option"}, "sshd_down": {},
    "same": {"port": PORT}, "busy": {"port": PORT, "by": "nginx"}, "reassert": {"detail": "занят <замок>"},
    "not_address": {"token": "мусор<b>"}, "ipv6": {"token": "2001:db8::<1>"}, "empty": {},
    "guard": {"detail": "nft: нет доступа"}, "old_plumbing": {},
}
TIMEOUTS = ({"on": True}, {"on": False})


class _OldGwSsh(GwSshMixin):
    """Прежняя обёртка над модулем, который отказывает заданным кодом."""

    def __init__(self, why: str, data: dict) -> None:
        def refuse(*_a, **_k):
            raise ApiError("failed", {"why": why, **data})
        self._stub = SimpleNamespace(port_change=refuse, port_busy=refuse, allow_add=refuse, filter_on=refuse,
                                     filter_off=refuse)

    def _ssh(self):
        return self._stub


def _old(op: str, why: str, data: dict) -> ServiceError:
    old = _OldGwSsh(why, data)
    call = {"gw.ssh_port_change": lambda: old.ssh_port_change(PORT), "gw.ssh_port_busy": lambda: old.ssh_port_busy(PORT),
            "gw.ssh_allow_add": lambda: old.ssh_allow_add("x"),
            "gw.ssh_filter_put": lambda: old.ssh_filter_on() if data.get("on", True) else old.ssh_filter_off()}[op]
    with pytest.raises(ServiceError) as e:
        call()
    return e.value


def _samples():
    for op, why in sorted(gw_words.WORDS):
        for data in (TIMEOUTS if why == "timeout" else (DATA[why],)):
            yield op, why, data


@pytest.mark.parametrize("op, why, data", list(_samples()))
def test_the_gateway_ssh_words_of_the_bot_are_the_words_of_the_old_wrapper(op, why, data):
    old = _old(op, why, data)
    said = refusals.said("failed", {"why": why, **data}, op)
    assert said is not None and said.text == str(old) and said.markup == bool(getattr(old, "html", False))
    refused = tag(RemoteError("failed", {"why": why, **data}, via="agent"), op)
    assert errors.error_html(refused) == errors.error_html(old)
    assert errors.error_text(refused) == errors.error_text(old)


def test_a_foreign_owner_is_a_refusal_with_the_fields_of_the_screen_not_words():
    data = {"kind": "omv", "where": "OMV: Службы → SSH", "port": 2222, "detail": "", "files": ["/etc/ssh/sshd_config"],
            "listening": 22}
    with pytest.raises(SshOwnerRefusal) as e:
        _OldGwSsh("foreign_owner", data).ssh_port_change(PORT)
    assert (e.value.owner.kind, e.value.owner.where, e.value.owner.port, e.value.owner.files, e.value.listening) == (
        "omv", "OMV: Службы → SSH", 2222, ["/etc/ssh/sshd_config"], 22)
    assert str(e.value) == "sshd_config принадлежит omv"
    assert ("gw.ssh_port_change", "foreign_owner") not in refusals.WORDS


def test_the_area_is_in_the_registry():
    assert set(gw_words.WORDS) <= set(refusals.WORDS) and gw_words.MARKUP <= refusals.MARKUP
