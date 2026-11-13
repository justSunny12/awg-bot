"""Слова действий доступа через шлюзы у бота: отказы — те же байты, что прежде говорили исключения
прежнего слоя; уведомление при включении — тот же текст замера, что строил прежний экран.

- гостевой экземпляр: развёртывание и списки — «На резерве это недоступно…», как отказ подмены
  прежнего слоя;
- переключение рукой: замок у автомата — слова замка тела, слота нет — слова поиска слота; отказ
  скрипта обвязки слов не имеет (прежде он уходил мимо обработчика);
- замер: трафик проходит или замерять нечего — уведомления нет; шлюз назван ссылкой на карточку, у
  шлюзов второго сервера — именем, без имени — «шлюз РФ-доступа».

Цена ошибки: человек слышит код вместо фразы или фразу не про то, что случилось; уведомление о лежащем
шлюзе со ссылкой на карточку, которой нет.
"""
from __future__ import annotations

import pytest

from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.reserve.guest.guest import GUEST_REFUSED
from awgbot.agent.routing.model import Probe
from awgbot.bot import errors, texts
from awgbot.bot.agent.refusal import tag
from awgbot.bot.screens import rfaccess as rf
from awgbot.bot.texts.refusals import routing as words
from awgbot.infra import routing as infra_routing
from awgbot.proto.errors import ApiError
from tests.routingstand import Stand

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("op", ["routing.provision", "routing.lists_refresh"])
def test_the_guest_hears_the_words_of_the_previous_refusal(op):
    e = tag(ApiError("failed", {"why": "guest"}), op)
    assert errors.spoken(e) and errors.error_text(e) == GUEST_REFUSED


def test_a_busy_lock_is_said_in_the_words_of_the_body(tmp_path):
    st = Stand(tmp_path / "k.db")
    try:
        st.slot(1, preferred=1)
        st.slot(2)
        st.w.busy = True
        with pytest.raises(ServiceError) as raised:
            st.r.gateway_switch(2, manual=True)
    finally:
        st.close()
    e = tag(ApiError("failed", {"why": "busy", "detail": str(raised.value)}), "routing.switch")
    assert errors.error_text(e) == str(raised.value) == words.BUSY


def test_a_missing_slot_and_a_refused_script_on_switching():
    gone = tag(ApiError("failed", {"why": "no_slot"}), "routing.switch")
    assert errors.error_text(gone) == "Такого шлюза нет"
    script = tag(ApiError("failed", {"why": "script", "detail": "nft"}), "routing.switch")
    assert not errors.spoken(script), "отказ скрипта — мимо обработчика, как прежде"


def _probe(verdict: str = "down", *, slot: int = 1, name: str = "NASPi", virtual: bool = False) -> Probe:
    return Probe(verdict=verdict, slot=slot, name=name, virtual=virtual)    # type: ignore[arg-type]


def test_a_passing_probe_or_nothing_to_probe_says_nothing():
    assert rf.probe_warning(None, "test_bot") == ""
    assert rf.probe_warning(_probe("ok"), "test_bot") == ""


@pytest.mark.parametrize("verdict, known", [("down", infra_routing.PROBE_DOWN), ("path", infra_routing.PROBE_NO_PATH)])
def test_the_warning_is_the_text_of_the_previous_screen(verdict, known):
    link = '<a href="https://t.me/test_bot?start=gw-1">NAS&lt;Pi&gt;</a>'
    assert rf.probe_warning(_probe(verdict, name="NAS<Pi>"), "test_bot") == texts.routing_gateway_warning(
        known, at_start=False, gw=link)


def test_the_gateway_is_named_without_a_card_where_there_is_none():
    plain = texts.routing_gateway_warning(infra_routing.PROBE_DOWN, at_start=False, gw="шлюзы &lt;Beta&gt;")
    assert rf.probe_warning(_probe(slot=29, name="шлюзы <Beta>", virtual=True), "test_bot") == plain
    assert rf.probe_warning(_probe(name="шлюзы <Beta>"), "") == plain, "без имени бота — текстом"
    nameless = texts.routing_gateway_warning(infra_routing.PROBE_DOWN, at_start=False, gw="")
    assert rf.probe_warning(_probe(slot=0, name=""), "test_bot") == nameless
    assert "Шлюз РФ-доступа" in nameless
