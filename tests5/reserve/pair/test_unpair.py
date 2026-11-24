"""`Pairing.unpair` («🗑 Удалить резерв», терминал) и слово `gone` второй стороны: что снято одной фиксацией, что
остаётся (настройка DNS-записи, итоги трафика по месяцам), отказы, что идёт после фиксации (зона, линк, РФ-доступ,
файервол); строки `pair.T37`, `T37r`, `T38`, `T39`, `T40`, `T05r` и `peer_admin.T11`, `T11b`."""
from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from awgbot.agent.kernel.host.errors import HostRefusal, HostRefused
from awgbot.agent.reserve.pair.api import LinkRefused
from awgbot.agent.reserve.pair.facts import CLOSE_S
from awgbot.agent.reserve.zone import model as zone_model
from awgbot.agent.wire.pair import words

from ._make import (LEFT_KEYS, PAIR_CIDR, SID, Rig, TestInviter, link_acceptor, link_inviter, net30, refusal_code,
                    subjects)

OTHER4 = "203.0.113.5"                                   # адрес принявшего в /30 не из настроек этого сервера
LOG = "awgbot.agent.reserve"


def _seed_state(rig: Rig) -> None:
    """Ключи `st_reserve` других подпакетов, настройка DNS-записи и итог месяца — как у живой пары."""
    rig.state.put("rsv_dns", '{"provider": "DUMMY", "token": "DUMMY-dns-token"}')
    rig.state.put("rsv_qkeys", '{"DUMMY": 1}')
    rig.state.put("rsv_pkg_in", '{"DUMMY": 2}')
    rig.store.month_put(None, "2025-12", "out", 1000, 2000)


def _zone_ops(rig: Rig) -> list[type]:
    return [type(c["op"]) for c in rig.zone.calls_of("execute")]


def _zone_phase(rig: Rig, phase: str) -> None:
    rig.zone.reset("state").answer_with("state", lambda: SimpleNamespace(phase=phase))


def _whole(rig: Rig) -> bool:
    return rig.store.peer() is not None and rig.keys.gens() == (1, 1) and rig.pair_view().state == "linked"


@pytest.mark.parametrize("by", ["button", "terminal"])
def test_unpair_drops_the_pair_in_one_fixation_and_keeps_dns_and_months(inviter: Rig, by: str):
    """Цена ошибки: после удаления остаются ключи и строки прежней пары (новая пара читает чужие отметки), либо
    стёрта настройка DNS-записи и итоги трафика — администратор настраивает провайдера заново и теряет учёт."""
    link_inviter(inviter)
    _seed_state(inviter)
    _zone_phase(inviter, "")
    got = inviter.pairing.unpair(by)
    inviter.drain()
    assert got == "Beta", "в ответе не имя бывшего второго сервера"
    assert inviter.store.peer() is None and inviter.keys.gens() == (0, 0)
    assert inviter.pair_view().state == "none"
    assert subjects(inviter.identity.calls_of("peer_admin_put")[-1]["bindings"]) == [], "роль не снята"
    assert inviter.admin_view().named is False and tuple(inviter.peer_admin.named()) == ()
    assert inviter.state.get("rsv_dns") is not None, "удаление пары стёрло настройку DNS-записи"
    assert all(inviter.state.get(k) is None for k in LEFT_KEYS), "ключи подпакетов пережили удаление пары"
    assert all(len(one.calls_of("unpaired")) == 1 for one in inviter.leftovers), "подпакет об удалении не узнал"
    assert [m.month for m in inviter.store.months()] == ["2025-12"], "итоги трафика по месяцам стёрты"
    assert words.Gone() in inviter.said, "второй стороне не сказано gone"
    assert "rollback" in inviter.host.ops(), "линк пары не снят"
    assert inviter.rfpeer.calls_of("drop"), "РФ-доступ через шлюзы второго сервера не снят"
    ops = _zone_ops(inviter)
    assert zone_model.ZoneLinksDrop in ops, f"стороны зоны не сняты: {ops}"
    assert zone_model.ZoneWipe not in ops, "снята зона без гостя — оболочка нужна готовности быть резервом"
    unpaired = inviter.events.of("evt_reservePair_unpaired")
    assert len(unpaired) == 1 and unpaired[0].fields.get("peer") == "Beta"
    assert inviter.fired("T37"), f"не по строке T37: {inviter.rules()}"
    assert inviter.fired("T11", "peer_admin"), f"роль не по строке peer_admin.T11: {inviter.rules('peer_admin')}"


@pytest.mark.parametrize("phase", ["taking", "serving", "relay"])
def test_a_zone_holding_the_guest_or_its_tail_goes_with_the_pair(inviter: Rig, phase: str):
    """Цена ошибки: пара снята, а гость второй стороны и пересылка его хвоста живут без автомата."""
    link_inviter(inviter)
    _zone_phase(inviter, phase)
    inviter.pairing.unpair()
    inviter.drain()
    ops = _zone_ops(inviter)
    want = [zone_model.ZoneTeardown, zone_model.ZoneWipe, zone_model.ZoneLinksDrop]
    assert [op for op in ops if op in want] == want, f"зона снята не целиком или не по порядку: {ops}"


def test_a_zone_whose_state_is_unknown_is_left_alone(inviter: Rig):
    """Цена ошибки: «не узнать» прочитано как «гость есть» — оболочка зоны снята у сервера, готового быть резервом."""
    link_inviter(inviter)
    inviter.zone.reset("state").raises("state", RuntimeError("DUMMY zone unread"))
    inviter.pairing.unpair()
    inviter.drain()
    assert inviter.store.peer() is None, "пара не снята из-за непрочитанной зоны"
    assert zone_model.ZoneWipe not in _zone_ops(inviter)


def test_unpair_without_a_pair_is_no_pair(inviter: Rig):
    """Цена ошибки: «удалить» без пары снимает чужие ключи или падает непонятно."""
    with pytest.raises(Exception) as got:
        inviter.pairing.unpair()
    assert refusal_code(got.value) == "no_pair"
    assert inviter.events.of("evt_reservePair_unpaired") == []


@pytest.mark.parametrize("where,want", [("away", "away"), ("hosting", "hosting")])
def test_unpair_while_users_are_moved_refuses_and_changes_nothing(acceptor: Rig, where: str, want: str):
    """Цена ошибки: пара снята, пока мои пользователи у второго сервера (или его — у меня), — вернуть их некуда."""
    link_acceptor(acceptor)
    getattr(acceptor, where)()
    named = tuple(acceptor.peer_admin.named())
    with pytest.raises(Exception) as got:
        acceptor.pairing.unpair()
    acceptor.drain()
    assert refusal_code(got.value) == want
    assert _whole(acceptor)
    assert words.Gone() not in acceptor.said, "gone ушло при отказе удаления"
    assert tuple(acceptor.peer_admin.named()) == named, "роль снята при отказе удаления"
    assert all(one.calls_of("unpaired") == [] for one in acceptor.leftovers), "отказ дошёл до записи"
    assert acceptor.events.of("evt_reservePair_unpaired") == []


def test_a_failure_inside_the_fixation_leaves_the_pair_whole(inviter: Rig):
    """Цена ошибки: удаление сорвалось на полпути — строки пары нет, а ключи и роль остались (или наоборот)."""
    link_inviter(inviter)

    def put(bindings):
        if not subjects(bindings):
            raise RuntimeError("DUMMY identity down")
        return None
    inviter.identity.reset("peer_admin_put").answer_with("peer_admin_put", put)
    with pytest.raises(Exception):
        inviter.pairing.unpair()
    assert inviter.store.peer() is not None, "строка пары снята без роли"
    assert inviter.keys.gens() == (1, 1), "ключи сняты без строки пары"
    assert inviter.pair_view().state == "linked"


def test_a_failing_neighbour_leaves_the_pair_and_every_neighbour_key(inviter: Rig):
    """Цена ошибки: один подпакет своё состояние о паре снял, другой отказал — пара стоит, а пакета второй стороны
    и отметок уже нет; либо пара снята, а после неё остались чужие ключи."""
    link_inviter(inviter)
    _seed_state(inviter)
    named = tuple(inviter.peer_admin.named())
    inviter.leftovers[1].reset("unpaired").raises("unpaired", RuntimeError("DUMMY neighbour down"))
    with pytest.raises(RuntimeError):
        inviter.pairing.unpair()
    inviter.drain()
    assert len(inviter.leftovers[0].calls_of("unpaired")) == 1, "до отказавшего подпакета очередь не дошла"
    assert _whole(inviter) and tuple(inviter.peer_admin.named()) == named
    assert all(inviter.state.get(k) is not None for k in LEFT_KEYS), "ключи первого подпакета сняты без пары"
    assert inviter.events.of("evt_reservePair_unpaired") == []
    assert inviter.rfpeer.calls_of("drop") == [] and "rollback" not in inviter.host.ops(), \
        "несостоявшееся удаление дошло до РФ-доступа или линка"


def test_unpair_goes_on_when_the_word_cannot_be_said(inviter: Rig):
    """Цена ошибки: без сессии со вторым сервером (он недоступен навсегда) пару не удалить."""
    link_inviter(inviter)
    inviter.session_up = False
    assert inviter.pairing.unpair() == "Beta"
    assert inviter.store.peer() is None and words.Gone() not in inviter.said


def test_a_firewall_that_would_not_redraw_does_not_fail_the_unpair(inviter: Rig):
    """Цена ошибки: отказ перерисовки файервола после удаления пары отдаётся администратору отказом удаления —
    пара при этом уже снята."""
    link_inviter(inviter)
    inviter.firewall.reset("sync").raises("sync", RuntimeError("DUMMY firewall down"))
    assert inviter.pairing.unpair() == "Beta"
    inviter.drain()
    assert inviter.store.peer() is None and inviter.pair_view().state == "none"


def test_the_acceptor_link_comes_down_by_its_own_net_after_the_pair_row_is_gone(acceptor: Rig):
    """Цена ошибки: линк принявшего стоит в подсети из приглашения, а снимается подсеть из настроек — его линк
    остаётся сиротой, а чужая подсеть задета."""
    inv = TestInviter(acceptor.clock)
    token = inv.token
    inv.token = lambda **over: token(**{"peer_addr": OTHER4, **over})
    link_acceptor(acceptor, inv)
    assert str(acceptor.store.peer().cidr) == net30(OTHER4) != PAIR_CIDR
    acceptor.pairing.unpair()
    assert acceptor.rfpeer.calls_of("drop"), "РФ-доступ не снят сразу после фиксации"
    assert "rollback" not in acceptor.host.ops(), "линк снят раньше РФ-доступа через него"
    acceptor.drain()
    rolled = acceptor.host.calls_of("rollback")
    assert rolled, "линк пары не снят"
    assert [str(c["link"].net) for c in rolled] == [net30(OTHER4)] * len(rolled), "снят не линк принявшего"


def _paired_on_another_net(acceptor: Rig) -> None:
    inv = TestInviter(acceptor.clock)
    token = inv.token
    inv.token = lambda **over: token(**{"peer_addr": OTHER4, **over})
    link_acceptor(acceptor, inv)


def _nets(rig: Rig) -> list[str]:
    return [str(c["link"].net) for c in rig.host.calls_of("rollback")]


def test_the_acceptor_link_comes_down_by_its_own_net_after_a_restart(acceptor: Rig):
    """Цена ошибки: процесс перезапущен между фиксацией удаления пары и снятием линка — описание линка жило в памяти
    процесса, и снимается подсеть из настроек: линк принявшего остаётся сиротой."""
    _paired_on_another_net(acceptor)
    acceptor.pairing.unpair()
    acceptor.rebuild()
    acceptor.drain()
    assert _nets(acceptor) == [net30(OTHER4)], "после перезапуска снят не линк принявшего"
    assert acceptor.fired("T37r"), f"исход снятия линка не по строке T37r: {acceptor.rules()}"


def test_the_retry_by_deadline_takes_down_the_same_pair_link(acceptor: Rig):
    """Цена ошибки: повтор снятия по сроку (строки пары уже нет) называет линк по настройкам."""
    _paired_on_another_net(acceptor)
    silent = HostRefused(HostRefusal(op="link.pair_rollback", code="busy"))
    acceptor.host.reset("rollback").raises("rollback", silent)
    acceptor.pairing.unpair()
    acceptor.drain()
    acceptor.rebuild()
    acceptor.clock.shift(seconds=CLOSE_S + 1)
    acceptor.drain()
    assert acceptor.fired("T37d"), f"срок снятия линка не по строке T37d: {acceptor.rules()}"
    acceptor.host.reset("rollback").answer("rollback", None)
    acceptor.clock.shift(seconds=CLOSE_S + 1)
    acceptor.drain()
    nets = _nets(acceptor)
    assert nets and set(nets) == {net30(OTHER4)}, f"повтор по сроку снял не линк принявшего: {nets}"


def test_gone_of_the_other_side_unpairs_here(acceptor: Rig):
    """Цена ошибки: второй сервер снял пару, а здесь она живёт — сессия стучится, переезд выбирает мёртвую пару;
    либо в ответ на `gone` уходит своё `gone`, и слова ходят по кругу."""
    link_acceptor(acceptor)
    acceptor.pairing.word_in(words.Gone(), sid=SID)
    acceptor.drain()
    assert acceptor.store.peer() is None and acceptor.pair_view().state == "none"
    assert acceptor.keys.gens() == (0, 0)
    assert len(acceptor.events.of("evt_reservePair_unpaired")) == 1
    assert words.Gone() not in acceptor.said, "на gone второй стороны сказано gone в ответ"
    assert acceptor.fired("T39"), f"не по строке T39: {acceptor.rules()}"


@pytest.mark.parametrize("where", ["away", "hosting"])
def test_gone_mid_move_keeps_the_pair(acceptor: Rig, where: str):
    """Цена ошибки: слово `gone` посреди переезда снимает пару — пользователи остаются на сервере, к которому больше
    не вернуться."""
    link_acceptor(acceptor)
    getattr(acceptor, where)()
    acceptor.pairing.word_in(words.Gone(), sid=SID)
    acceptor.drain()
    assert acceptor.store.peer() is not None and acceptor.pair_view().state == "linked"
    assert acceptor.events.of("evt_reservePair_unpaired") == []


def test_a_late_st_after_unpair_does_not_bring_the_pair_back(inviter: Rig):
    """Цена ошибки: запоздалое `st` прежней пары заводит строку пары заново."""
    from ._make import peer_st
    link_inviter(inviter)
    inviter.pairing.unpair()
    inviter.drain()
    inviter.pairing.word_in(peer_st(), sid=SID)
    assert inviter.store.peer() is None and inviter.pair_view().state == "none"


# ── линк не снялся ───────────────────────────────────────────────────────────
def test_a_pair_link_that_would_not_come_down_is_named_and_holds_nothing(inviter: Rig, caplog):
    """Цена ошибки: отказ снятия линка оставляет удаление пары на шаге ожидания — новое приглашение не выпустить;
    либо о линке-сироте никто не узнаёт."""
    link_inviter(inviter)
    inviter.host.reset("rollback").raises("rollback", LinkRefused("link_down", "DUMMY tail"))
    synced = len(inviter.firewall.calls_of("sync"))
    inviter.pairing.unpair()
    assert len(inviter.firewall.calls_of("sync")) > synced, "файервол после удаления пары не перерисован"
    with caplog.at_level(logging.WARNING, logger=LOG):
        inviter.drain()
    assert inviter.fired("T37r"), f"исход снятия линка не по строке T37r: {inviter.rules()}"
    assert [r for r in caplog.records if r.levelno >= logging.WARNING], "неснятый линк в журнале не назван"
    inviter.host.reset("rollback").answer("rollback", None)
    assert inviter.pairing.issue().invite.id, "после удаления пары приглашение не выпускается"


def test_an_invitation_link_that_would_not_come_down_still_closes(inviter: Rig, caplog):
    """Цена ошибки: приглашение с неснявшимся линком висит закрывающимся — ни отменить, ни выпустить новое."""
    invited = inviter.pairing.issue()
    inviter.host.reset("rollback").raises("rollback", LinkRefused("link_down", "DUMMY tail"))
    inviter.pairing.cancel(invited.invite.id)
    with caplog.at_level(logging.WARNING, logger=LOG):
        inviter.drain()
    assert inviter.pair_view().state == "none" and inviter.pairing.invite() is None
    assert inviter.fired("T05r"), f"исход снятия линка не по строке T05r: {inviter.rules()}"
    assert [r for r in caplog.records if r.levelno >= logging.WARNING], "неснятый линк в журнале не назван"
