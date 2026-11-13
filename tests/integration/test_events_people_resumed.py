"""Снятие приостановки через настоящую (строгую) очередь событий: по сроку, кодом из письма,
владельцем со своего экрана, администратором (экраном снятия, продлением, снятием блокировки).
Кому (аккаунты, на которые событие доставит интерфейс Telegram, — те же, что у прежнего
уведомления), каким вариантом, с какими полями и кнопками, сколько раз: держателю — по
событию на каждое его устройство профиля, владельцу — одно; снявшему владельцу — итог на
экране, а не сообщение; администратору решает тумблер; снятие блокировки модулем блокировок
закрывает приостановку само и говорит о ней держателю один раз.

Цена ошибки: держатель не узнаёт, что доступ вернулся (или узнаёт об одном устройстве из
двух), владелец получает сообщение о том, что сделал сам, администратор с выключенным
тумблером всё равно тревожит пользователя, держатель получает два сообщения на одно снятие.
"""
from __future__ import annotations

import datetime

import pytest

from awgbot.agent.blocks import ClientBlock
from awgbot.bot import keyboards as kb
from awgbot.bot import notifier
from awgbot.bot.callbacks import ClientCB, PauseCB
from awgbot.bot.events import markup
from awgbot.bot.handlers import admin as ah
from awgbot.bot.handlers import client as ch
from awgbot.common import config
from awgbot.domain.services.blocks import _WORD
from awgbot.proto import events as ev
from awgbot.util import timeutil
from tests import eventkit, eventto
from tests.botagent import Thin
from tests.conftest import FakeCallback, FakeMessage, FakeState

pytestmark = pytest.mark.integration


def _admin(services) -> Thin:
    """Обработчик над агентом от администратора — агент знает его, как после старта службы."""
    services.ensure_admin_client()
    return Thin(services, config.ADMIN_ID, role="admin")


RESUMED = ev.evt_subscription_resumed


def _lent(services, make_active_client, owner_tg, holder_tg, n=2):
    """Профиль на годовой подписке: своё устройство и `n` устройств, переданных одному держателю."""
    owner = make_active_client(name="o", tg_id=owner_tg, period_kind="year")
    services.add_device(owner.id, "DUMMY-own")
    lent = []
    for i in range(n):
        dc = services.add_device(owner.id, f"DUMMY-lent{i}")
        services.activate_friend(services.make_device_friendly(dc.device_id), tg_id=holder_tg)
        lent.append(dc.device_id)
    return owner, lent


def _paused(services, cid, days=7):
    ok, *_ = services.enter_pause(cid, days)
    assert ok
    eventkit.take(services)                                  # «приостановлено» держателям — не этот шаг


def _resumed(services, step) -> list:
    return eventto.fresh(services, step, RESUMED)


def _by_role(services, events) -> dict:
    out: dict = {}
    for e in events:
        out.setdefault(e.role, []).append(e)
    return out


def _holders_told(services, events, holder_tg, lent, variant):
    """Держателю — по событию на каждое переданное устройство, на его аккаунт, без кнопки подписки."""
    assert sorted(e.fields["device"]["id"] for e in events) == sorted(lent), events
    for e in events:
        assert (e.variant, eventto.accounts(services, e)) == (variant, [holder_tg]), e
        assert markup.of(e.actions, e.fields) == kb.hide_only(), e
        assert "at" in e.fields


def _cb(bot, uid):
    nav = FakeMessage(chat_id=uid, user_id=uid, bot=bot)
    return FakeCallback(message=nav, user_id=uid, bot=bot), nav


# ── по сроку и кодом из письма ───────────────────────────────────────────────

def test_the_term_ending_tells_the_owner_once_and_the_holder_per_device(services, fake_awg, make_active_client):
    owner, lent = _lent(services, make_active_client, 7601, 7602)
    _paused(services, owner.id)
    long_ago = timeutil.to_iso(timeutil.now() - datetime.timedelta(days=30))
    with services.db._tx() as c:
        c.execute("UPDATE client_pause SET pause_active_since = ? WHERE client_id = ?", (long_ago, owner.id))
    returned: list = []
    got = _by_role(services, _resumed(services, lambda: returned.append(services.check_pauses())))
    assert returned == [[]], "уведомлений такт больше не отдаёт"
    user, = got["user"]
    assert (user.variant, eventto.accounts(services, user)) == ("auto", [7601])
    assert user.fields["profile"]["id"] == owner.id and user.fields["days"] == 7
    assert timeutil.parse_iso(user.fields["end"]) == timeutil.parse_iso(services.db.get_client(owner.id).period_end)
    assert markup.of(user.actions, user.fields) == kb.hide_only(), "у прежнего уведомления кнопки не было"
    _holders_told(services, got["holder"], 7602, lent, "auto")


def test_the_code_from_a_letter_tells_the_owner_and_the_holder(services, fake_awg, make_active_client):
    owner, lent = _lent(services, make_active_client, 7603, 7604)
    ok, _r, _n, code = services.enter_pause(owner.id, 7)
    assert ok and code
    eventkit.take(services)
    got = _by_role(services, _resumed(services, lambda: services.resume_by_email_code(code)))
    user, = got["user"]
    assert (user.variant, eventto.accounts(services, user)) == ("email_code", [7603])
    assert user.fields["days"] in (0, 1), "дни приостановки — по факту, с округлением вверх"
    assert "end" not in user.fields and markup.of(user.actions, user.fields) == kb.hide_only()
    _holders_told(services, got["holder"], 7604, lent, "email_code")
    assert _resumed(services, lambda: services.resume_by_email_code(code)) == [], "код одноразовый"


# ── владелец сам ─────────────────────────────────────────────────────────────

async def test_the_owner_lifting_his_pause_tells_only_the_holders(services, fake_bot, fake_awg, make_active_client):
    owner, lent = _lent(services, make_active_client, 7605, 7606)
    _paused(services, owner.id)
    cl = services.db.get_client(owner.id)
    cb, _nav = _cb(fake_bot, 7605)
    from tests.botagent import Thin
    await Thin(services, 7605, cl)(ch.pause_resume, cb, PauseCB(action="resume", ref=owner.id))
    assert not services.db.get_client(owner.id).is_paused
    got = _by_role(services, eventkit.queued(services, RESUMED))
    assert set(got) == {"holder"}, "снявшему — итог на экране, а не сообщение"
    _holders_told(services, got["holder"], 7606, lent, "by_owner")
    assert [r for r in fake_bot.records if r[0] == "send_message"] == [], "мимо очереди"


# ── администратор ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("notify", [True, False])
async def test_the_admin_lifting_a_pause_follows_the_toggle_for_the_owner_only(
        services, fake_bot, fake_awg, make_active_client, notify):
    owner, lent = _lent(services, make_active_client, 7607, 7608)
    _paused(services, owner.id)
    st = FakeState()
    await st.update_data(notify=notify)
    cb, card = _cb(fake_bot, config.ADMIN_ID)
    services.db.nav_touch(config.ADMIN_ID, card.message_id)
    await _admin(services)(ah.admin_resume_pause_yes, cb, ClientCB(action="resume_pause_yes", client_id=owner.id),
                           state=st)
    got = _by_role(services, eventkit.queued(services, RESUMED))
    _holders_told(services, got.pop("holder"), 7608, lent, "by_admin")
    if not notify:
        assert got == {}, "тумблер выключен — пользователю ничего"
        return
    user, = got["user"]
    end = services.db.get_client(owner.id).period_end
    assert (user.variant, eventto.accounts(services, user)) == ("by_admin", [7607])
    assert user.fields["profile"] == {"id": owner.id, "name": "o"}
    assert timeutil.parse_iso(user.fields["end"]) == timeutil.parse_iso(end)
    assert markup.of(user.actions, user.fields) == notifier.action_markup(("sub", 0))


async def test_the_admin_lifting_the_pause_of_his_own_profile_tells_him_nothing(
        services, fake_bot, fake_awg, make_active_client):
    me = make_active_client(name="me", tg_id=config.ADMIN_ID, period_kind="year")
    _paused(services, me.id)
    cb, card = _cb(fake_bot, config.ADMIN_ID)
    services.db.nav_touch(config.ADMIN_ID, card.message_id)
    await _admin(services)(ah.admin_resume_pause_yes, cb, ClientCB(action="resume_pause_yes", client_id=me.id),
                           state=FakeState())
    assert not services.db.get_client(me.id).is_paused
    assert eventkit.queued(services, RESUMED) == []


def test_an_extension_closing_a_pause_tells_the_holders_lifted_by_the_admin(services, fake_awg, make_active_client):
    owner, lent = _lent(services, make_active_client, 7609, 7610)
    _paused(services, owner.id)
    got = _by_role(services, _resumed(services, lambda: services.extend_period(owner.id, "year", True)))
    assert set(got) == {"holder"}, "владельцу — продление, а не снятие"
    _holders_told(services, got["holder"], 7610, lent, "by_admin")


def test_unblocking_a_profile_on_an_admin_pause_tells_the_holder_of_the_pause_first(
        services, fake_awg, make_active_client):
    """Снятие блокировки закрывает приостановку администратора: «доступ снова активен» — по
    устройству, чей доступ вернулся с её снятием, затем слова о снятии блокировки — как прежде."""
    owner, lent = _lent(services, make_active_client, 7611, 7612, n=1)
    services.block_client_manual(owner.id, ClientBlock.ADMIN_NOTIFIED, notify=False, pause_days=0)
    services.db.update_device_fields(lent[0], block_reason=0)       # доступ устройства держит только приостановка
    eventkit.take(services)
    services.unblock_client_manual(owner.id, ClientBlock.ADMIN_NOTIFIED, notify=True)
    holder = [e for e in eventkit.queued(services) if e.role == "holder"]
    assert [e.kind for e in holder][:1] == [RESUMED], holder
    _holders_told(services, [e for e in holder if e.kind == RESUMED], 7612, lent, "by_admin")


def test_the_pause_closed_by_the_blocks_module_is_told_by_the_subscription_once(services, fake_awg,
                                                                                 make_active_client):
    """Модуль блокировок, снимая блокировку профиля на приостановке администратора, закрывает её
    сам — операцией модуля подписок: держателю о ней те же слова, что прежде говорило снятие
    приостановки администратором перед снятием блокировки, и один раз."""
    owner, lent = _lent(services, make_active_client, 7613, 7614, n=1)
    services.block_client_manual(owner.id, ClientBlock.ADMIN_NOTIFIED, notify=False, pause_days=0)
    services.db.update_device_fields(lent[0], block_reason=0)
    eventkit.take(services)
    services.agent.blocks.profile_unblock(owner.id, [_WORD[int(ClientBlock.ADMIN_NOTIFIED)]])
    assert not services.db.get_client(owner.id).is_paused, "приостановка не закрыта"
    _holders_told(services, eventkit.queued(services, RESUMED), 7614, lent, "by_admin")
