"""Пара после сопряжения на сервисах: `st` второй стороны (смена имени,
адреса, admin_id, совместимости), живость линка пары тактом планировщика,
уведомления после сопряжения, удаление пары с обеих сторон, роль админа
второго сервера и её сводка.

Цена ошибки: смена admin_id второй стороны, после которой прежний аккаунт
ещё видит экран резерва, — чужой человек читает состояние этого сервера;
удаление пары, пока пользователи у резерва, — пользователи без сервера и без пути
назад; «недоступен» дважды или ни разу — админ не верит уведомлениям;
сводка экрана роли с полями пользователей — админ другого сервера видит чужих
пользователей.
"""
from __future__ import annotations

import pytest

from awgbot.common import config
from awgbot.common.compat import COMPAT_FLOOR
from awgbot.domain.services.reserve import compat
from awgbot.domain.services.types import ServiceError
from awgbot.util import pairproto
from tests import botagent

from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration._reserve_common import ADMIN, PEER_ADMIN

pytestmark = pytest.mark.integration
rsv = rc.rsv
followed_cache = botagent.followed_cache


def _st(**over) -> dict:
    body = {"ready": True, "name": "Beta", "version": "4.0.0", "caps": list(compat.CAPS), "gen": 0, "ports": [45871],
            "self": rc.HOST_B, "out": "home", "in": "idle", "pkg": {"gen": 0, "fp": ""},
            "admin_id": PEER_ADMIN, "admin_opened": False, "gw": True, "floor": COMPAT_FLOOR}
    body.update(over)
    return body


@pytest.fixture()
def paired(services, rsv):
    rc.pair_as_inviter(services, rsv)
    eventkit.take(services)
    return rsv


def _told(services, kind: str) -> list:
    """События `kind`, выпущенные с прошлого вызова (очередь забирается целиком)."""
    return [e for e in eventkit.take(services) if e.kind == kind]


# ── st ───────────────────────────────────────────────────────────────────────

def test_my_st_passes_the_dictionary_and_says_who_my_admin_is(services, paired):
    body = services.reserve_st_body()
    pairproto.check(pairproto.PAIR_PROTO, "st", body, pairproto.INVITER)
    assert body["admin_id"] == ADMIN and body["ready"] is True and body["name"] == "Alpha"


def test_a_changed_admin_id_rebinds_the_role_and_notifies_once(services, paired, followed_cache):
    seen = followed_cache
    seen.put(777, "client", None)
    services.reserve_st_in(_st(admin_id=555))
    assert services.reserve_peer_admin_id() == 555
    assert services.reserve_is_peer_admin(555) and not services.reserve_is_peer_admin(PEER_ADMIN), \
        "прежний аккаунт сохранил роль"
    assert seen.get(777) is None, "кэш доступа не сброшен — прежний аккаунт ещё 15 с с ролью"
    changed = _told(services, ev.evt_reservePair_admin_changed)
    assert len(changed) == 1 and changed[0].role == "admin" and changed[0].fields == {"peer": "Beta"}, changed
    services.reserve_st_in(_st(admin_id=555))
    assert not _told(services, ev.evt_reservePair_admin_changed), "уведомление о смене админа второй раз"


def test_the_first_admin_id_binds_quietly(services, rsv):
    """Строка пары без admin_id (0): первое значение — привязка, не «смена»."""
    rc.pair_row(services, admin=0)
    eventkit.take(services)
    services.reserve_st_in(_st(admin_id=PEER_ADMIN))
    assert services.reserve_peer_admin_id() == PEER_ADMIN
    assert not _told(services, ev.evt_reservePair_admin_changed)


def test_st_updates_the_name_and_the_address(services, paired):
    services.reserve_st_in(_st(name="Beta-2", self="203.0.113.70"))
    peer = services.reserve_peer()
    assert (peer["name"], peer["host"]) == ("Beta-2", "203.0.113.70")


def test_st_with_a_new_name_and_a_new_admin_writes_the_pair_row_at_once(services, paired, monkeypatch):
    """Имя, адрес и администратор второго сервера из одного `st` — одной записью:
    сорвалась запись администратора — имя и адрес прежние, а не наполовину новые."""
    real, broken = services.db.reserve_peer_admin_set, [True]

    def flaky(tg_id):
        if broken:
            broken.clear()
            raise RuntimeError("DUMMY: запись не прошла")
        real(tg_id)
    monkeypatch.setattr(services.db, "reserve_peer_admin_set", flaky)
    before = services.reserve_peer()
    with pytest.raises(RuntimeError):
        services.reserve_st_in(_st(name="Beta-2", self="203.0.113.70", admin_id=555))
    peer = services.reserve_peer()
    assert (peer["name"], peer["host"], services.reserve_peer_admin_id()) == \
        (before["name"], before["host"], PEER_ADMIN), "строка пары записана наполовину"
    assert (before["name"], before["host"]) != ("Beta-2", "203.0.113.70")
    assert not _told(services, ev.evt_reservePair_admin_changed), "запись сорвалась, а о смене сказано"
    services.reserve_st_in(_st(name="Beta-2", self="203.0.113.70", admin_id=555))
    peer = services.reserve_peer()
    assert (peer["name"], peer["host"], services.reserve_peer_admin_id()) == ("Beta-2", "203.0.113.70", 555)
    assert len(_told(services, ev.evt_reservePair_admin_changed)) == 1, "смена, записанная вторым st, не сказана"


def test_a_newer_peer_turns_its_direction_off_once(services, paired):
    """Т-РУ9: второй сервер обновился (v4.1.0), этот — v4.0.0: его пользователей
    этот сервер больше не примет — уведомление один раз на расхождение."""
    services.reserve_st_in(_st())
    eventkit.take(services)
    assert not eventkit.of(services.reserve_st_in(_st(version="4.1.0")), ev.evt_reservePair_direction_off)
    off = _told(services, ev.evt_reservePair_direction_off)
    assert len(off) == 1, "направление выключилось по версии молча"
    assert off[0].role == "admin" and off[0].fields["peer"] == "Beta" and off[0].fields["direction"] == "in", off[0].fields
    assert not services.reserve_st_in(_st(version="4.1.0")) and not eventkit.queued(services), \
        "то же расхождение — второе уведомление"


def test_a_peer_that_lost_a_capability_turns_my_direction_off_once(services, paired):
    """Второй сервер откатился на выпуск без зоны (`zone1`): мои пользователи к нему
    не переедут — уведомление один раз, повтор того же `st` — тишина."""
    services.reserve_st_in(_st())
    eventkit.take(services)
    caps = [c for c in compat.CAPS if c != "zone1"]
    assert not eventkit.of(services.reserve_st_in(_st(caps=caps)), ev.evt_reservePair_direction_off)
    off = _told(services, ev.evt_reservePair_direction_off)
    assert len(off) == 1 and "принимать пользователей" in off[0].fields["reason"], [e.fields for e in off]
    assert off[0].fields["direction"] == "out", off[0].fields
    assert not services.reserve_st_in(_st(caps=caps)) and not eventkit.queued(services)


def test_a_peer_without_quo1_makes_both_directions_not_ready_and_says_so_once(services, paired):
    """Второй сервер откатился ниже 4.2.0 (`quo1` нет): переезд решает кворум, а
    прежних правил больше нет — направления «туда» и «сюда» не готовы, Т-РУ9 один
    раз; вернул `quo1` — «снова совместим» один раз."""
    services.reserve_st_in(_st())
    assert services.reserve_directions()["out"][0], f"подготовка: {services.reserve_directions()}"
    caps = [c for c in compat.CAPS if c != "quo1"]
    eventkit.take(services)
    notes = services.reserve_st_in(_st(caps=caps))
    dirs = services.reserve_directions()
    assert not dirs["out"][0], f"без quo1 у второй стороны мои пользователи к ней «переедут»: {dirs}"
    assert not eventkit.of(notes, ev.evt_reservePair_direction_off), "прежним путём"
    off = _told(services, ev.evt_reservePair_direction_off)
    assert len(off) == 1, [e.fields for e in off]
    assert not services.reserve_st_in(_st(caps=caps)) and not eventkit.queued(services), "Т-РУ9 повторилось на тот же st"
    services.reserve_st_in(_st())
    assert len(_told(services, ev.evt_reservePair_direction_on)) == 1


def _side(caps, **over) -> dict:
    d = {"version": "4.2.0", "ready": True, "caps": list(caps), "gw": True, "floor": "4.0.0", "gen": 1,
         "ports": [45871], "name": "Beta"}
    d.update(over)
    return d


def test_direction_ready_without_quo1_on_either_side_is_not_ready_both_ways():
    """Переезд решает кворум: сторона без `quo1` (откат ниже 4.2.0) — направление
    не готово в обе стороны: ни мои пользователи к ней, ни её — ко мне."""
    full = list(compat.CAPS)
    old = [c for c in full if c != "quo1"]
    assert compat.direction_ready(_side(full, ports=[1]), _side(full, ports=[2]))[0], "подготовка: оба 4.2.0 — готово"
    ok_out, why_out = compat.direction_ready(_side(full, ports=[1]), _side(old, ports=[2]))
    assert not ok_out, "к стороне без quo1 «переедут»"
    ok_in, why_in = compat.direction_ready(_side(old, ports=[1]), _side(full, ports=[2]))
    assert not ok_in, f"пользователи стороны без quo1 «переедут» сюда — кворума о ней нет: {why_in}"


def test_vote1_is_no_capability_any_more():
    assert "vote1" not in compat.CAPS, "возможность матрицы vote1 всё ещё объявляется"
    assert "quo1" in compat.CAPS


def test_compatibility_back_says_so_once(services, paired):
    """Т-РУ9: расхождение ушло (вторая сторона вернула возможность) —
    «снова совместим» один раз."""
    services.reserve_st_in(_st())
    caps = [c for c in compat.CAPS if c != "zone1"]
    services.reserve_st_in(_st(caps=caps))
    eventkit.take(services)
    assert not eventkit.of(services.reserve_st_in(_st()), ev.evt_reservePair_direction_on), "прежним путём"
    back = _told(services, ev.evt_reservePair_direction_on)
    assert len(back) == 1 and back[0].fields == {"peer": "Beta", "direction": "out"}, [e.fields for e in back]
    services.reserve_st_in(_st())
    assert not _told(services, ev.evt_reservePair_direction_on)


def test_a_changed_wording_of_the_same_reason_is_not_a_second_notification(services, paired):
    """Т-РУ9 один раз на расхождение, а не на формулировку: второй сервер обновился ещё
    раз (v4.1.0 → v4.2.0) — причина та же, слова другие; текст в отметке обновляется тихо,
    «снова совместим» — когда расхождение ушло."""
    services.reserve_st_in(_st())
    eventkit.take(services)
    services.reserve_st_in(_st(version="4.1.0"))
    assert _told(services, ev.evt_reservePair_direction_off)
    services.reserve_st_in(_st(version="4.2.0"))
    assert not _told(services, ev.evt_reservePair_direction_off), "смена слов причины — второе уведомление"
    assert "4.2.0" in services.rsv_get("rsv_view")["compat"]["in"], "текст причины в отметке не обновился"
    services.reserve_st_in(_st())
    assert len(_told(services, ev.evt_reservePair_direction_on)) == 1


def test_my_own_update_turns_my_direction_off_once(services, paired, monkeypatch):
    """Т-РУ9: этот сервер обновился до v4.1.0, второй остался на v4.0.0 —
    его `st` после переподключения прежний, но мои пользователи к нему больше не
    переедут: уведомление один раз."""
    services.reserve_st_in(_st())
    eventkit.take(services)
    monkeypatch.setattr(config, "INSTALLED_VERSION", "4.1.0")
    services.reserve_st_in(_st())
    off = _told(services, ev.evt_reservePair_direction_off)
    assert len(off) == 1, "после своего обновления направление выключилось молча"
    assert off[0].fields["direction"] == "out", off[0].fields


def test_st_with_garbage_numbers_does_not_crash(services, paired):
    services.reserve_st_in(_st(ports=["443", 45871, None]))
    assert services.reserve_peer_state()["ports"] == [45871]


# ── удаление ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("direction,state,frag", [("out", "away", "сейчас у «Beta»"), ("out", "leaving", "у «Beta»"),
                                                   ("in", "serving", "сейчас здесь"), ("in", "taking", "здесь")])
def test_unpair_is_refused_while_clients_are_moved(services, paired, direction, state, frag):
    getattr(services, f"reserve_set_{direction}")(state)
    assert frag in services.reserve_unpair_check()
    with pytest.raises(ServiceError, match="сначала верни"):
        services.reserve_unpair()
    assert services.reserve_paired() and "--rollback" not in paired.modes


def test_unpair_drops_the_link_the_row_the_keys_and_the_role(services, paired, followed_cache):
    seen = followed_cache
    seen.put(PEER_ADMIN, "stranger", None)
    services.reserve_unpair()
    assert not services.reserve_paired() and paired.modes[-1] == "--rollback" and not paired.conf.exists()
    assert all(services.rsv_get(k) == {} for k in ("rsv_keys", "rsv_peer_state", "rsv_peer_admin", "rsv_out")), \
        "ключи резерва пережили удаление пары"
    assert not services.reserve_is_peer_admin(PEER_ADMIN), "роль админа второго сервера пережила пару"
    assert seen.get(PEER_ADMIN) is None
    assert services.reserve_code() == "" and services.reserve_link_role() == ""
    assert paired.fw[-1] is False, "файервол не перерисован после удаления"


def test_gone_from_the_peer_while_moved_keeps_the_pair(services, paired):
    """Посреди переезда `gone` приходит только гонкой с его началом (отправитель шлёт его после
    своей проверки переезда): снятие оставило бы пользователей без автомата и без возврата —
    пара остаётся, о снятии не сказано."""
    services.reserve_set_out("away")
    eventkit.take(services)
    assert services.reserve_peer_gone() == []
    assert services.reserve_paired()
    assert eventkit.taken(services) == []


def test_unpair_without_a_pair_is_refused(services, rsv):
    with pytest.raises(ServiceError, match="[Рр]езерва нет"):
        services.reserve_unpair()


# ── живость: такт ────────────────────────────────────────────────────────────

class _Rx:
    """Счётчик линка пары и часы такта: alive — вторая сторона шлёт keepalive
    (счётчик растёт на каждом чтении), иначе застыл; часы модуля живости —
    те же, что у тактов (слово по каналу отмечается ими)."""
    def __init__(self, services, monkeypatch):
        import types
        from awgbot.domain.services.reserve import liveness as lvm
        self.value, self.alive, self.clock = 100, False, 1000.0
        monkeypatch.setattr(lvm, "time", types.SimpleNamespace(monotonic=lambda: self.clock))

        def read():
            if self.alive:
                self.value += 148
            return self.value
        monkeypatch.setattr(services, "_pair_rx", read)

    def ticks(self, services, start: float, end: float):
        out = []
        t = start
        while t <= end:
            self.clock = t
            out.append(services.reserve_liveness_tick(now=t))
            t += 5
        return out


def test_down_and_back_notify_once_each(services, paired, monkeypatch):
    rx = _Rx(services, monkeypatch)
    acts = rx.ticks(services, 1000, 1200)
    assert all(notes == [] for _, notes in acts)
    downs = _told(services, ev.evt_reservePair_peer_down)
    assert len(downs) == 1 and downs[0].role == "admin", downs
    assert downs[0].fields == {"peer": "Beta", "since": services.reserve_down_since()}, downs[0].fields
    assert [a for a, _ in acts].count("ping") == 3
    assert [a for a, _ in acts].count("down") == 1, "такт не сказал каналу «down» — полуоткрытая сессия останется"
    assert services.reserve_peer_seen() == "down" and services.reserve_down_since()
    rx.alive = True
    back = rx.ticks(services, 1205, 1400)
    told = eventkit.take(services)
    assert [e.kind for e in told] == [ev.evt_reservePair_peer_up], told
    assert [a for a, _ in back].count("up") == 1, "такт не сказал каналу «up» — клиент досиживает отступ"
    assert services.reserve_peer_seen() == "ok" and services.reserve_down_since() == ""


def test_a_word_on_the_channel_after_down_still_says_back_once(services, paired, monkeypatch):
    """«Недоступен» ушло, затем вторая сторона вернулась и первым дошло слово
    по каналу (сессия открылась раньше такта, увидевшего рост счётчика), —
    «снова на связи» всё равно приходит, один раз: иначе админ остаётся с
    последним уведомлением «недоступен» при живой паре, а `down_since` в
    карточке не снимается."""
    rx = _Rx(services, monkeypatch)
    rx.ticks(services, 1000, 1100)
    assert services.reserve_peer_seen() == "down"
    eventkit.take(services)
    rx.clock = 1102
    services.reserve_session_opened({"caps": []})
    rx.ticks(services, 1105, 1105)                        # счётчик стоит: «снова на связи» — только по слову
    back = _told(services, ev.evt_reservePair_peer_up)
    assert len(back) == 1, f"после слова по каналу «снова на связи» не пришло: {back}"
    assert services.reserve_down_since() == "", "в карточке «нет связи с …» при живой паре"


def test_a_pong_with_a_stranger_nonce_is_not_life(services, paired, monkeypatch):
    rx = _Rx(services, monkeypatch)
    acts = rx.ticks(services, 1000, 1040)
    assert acts[-1][0] == "ping"
    services.reserve_pong_in("чужой-нонс")
    assert services.reserve_peer_seen() == "suspect", "pong с чужим нонсом снял подозрение"
    services.reserve_pong_in(services.reserve_ping_nonce())
    assert services.reserve_peer_seen() == "ok"


def test_no_pair_no_liveness(services, rsv, monkeypatch):
    rx = _Rx(services, monkeypatch)
    acts = rx.ticks(services, 1000, 1200)
    assert all(a == ("", []) for a in acts), "без пары такт живости что-то делает"


# ── роль админа второго сервера ─────────────────────────────────────────────

def test_the_role_belongs_to_exactly_the_peer_admin(services, paired):
    assert services.reserve_is_peer_admin(PEER_ADMIN)
    assert not services.reserve_is_peer_admin(PEER_ADMIN + 1)
    assert not services.reserve_is_peer_admin(ADMIN)


def test_the_same_admin_id_on_both_servers_is_the_admin_not_the_role(services, rsv):
    rc.pair_row(services, admin=ADMIN)
    assert not services.reserve_is_peer_admin(ADMIN), "свой админ попал в роль админа второго сервера"


SUMMARY_KEYS = {"rfpeer", "code_by", "gw_views", "peer", "me", "version", "direction_in", "awg_ok", "link_online", "seen", "down_since", "inn",
                "in_since", "pkg_at", "pkg_gen", "rf_via_mine", "has_gateway", "traffic", "peer_ready", "my_ready",
                "code_needed", "code_since", "in_kind", "zone_links",
                "mem_free", "has_client", "self_admin", "tg_pool", "quorum"}        # quorum — Т-К22 (4.2.0)


def test_the_role_summary_has_no_client_fields(services, paired, make_active_client, monkeypatch):
    """Сторож: сводка экрана роли — из таблицы пары, ключей `rsv_*` и
    счётчиков; новых полей без пересмотра нет, пользователей этого сервера в ней
    нет ни одним значением."""
    who = make_active_client(name="Иван Секретный", tg_id=5050)
    services.add_device(who.id, "Телефон-Ивана")
    monkeypatch.setattr(services, "server_ok", lambda: True)
    d = services.reserve_peer_admin_summary()
    assert set(d) == SUMMARY_KEYS, f"поля сводки разошлись: {set(d) ^ SUMMARY_KEYS}"
    flat = repr(d)
    assert "Иван" not in flat and "Телефон" not in flat and "5050" not in flat, "в сводке роли данные пользователя"
    assert set(d["peer"]) <= {"id", "name", "host", "pair_if", "pair_port", "peer_port", "pair_cidr", "listener",
                              "bot_username", "peer_admin_id", "created_at"}


def test_opening_the_bot_is_remembered_once(services, paired):
    services.reserve_peer_admin_opened()
    first = services.rsv_get("rsv_peer_admin")["opened_at"]
    services.reserve_peer_admin_opened()
    assert services.rsv_get("rsv_peer_admin")["opened_at"] == first
    assert services.reserve_st_body()["admin_opened"] is True


# ── базы серверов — копии одной: пара сопряжена до сверки линий ─────────────

def _same_base_st(services, **over) -> dict:
    return _st(jrn={"mine": {"line": services.db.jrn_line()}}, **over)


def test_a_paired_pair_on_one_base_line_is_told_once_and_marked_for_the_card(services, paired):
    """Один сервер поднят из копии другого, а пара сопряжена раньше, чем сопряжение стало
    сверять линии: журнал данных пары сторон не различает, правки теряются молча. Прежде об
    этом знал только журнал службы — теперь администратору одно сообщение на пару (со звуком)
    и строка в карточке резерва, пока пара стоит."""
    from awgbot.bot.texts.reserve.section import card
    from awgbot.proto import events as ev
    from tests import eventkit
    notes = services.reserve_st_in(_same_base_st(services))
    assert eventkit.of(notes, ev.evt_reservePair_same_base) == [], "прежним путём"
    told = _told(services, ev.evt_reservePair_same_base)
    assert [(e.role, e.urgency, e.fields) for e in told] == [("admin", "normal", {"peer": "Beta"})], told
    assert services.reserve_peer_state().get("same_base") is True
    services.reserve_st_in(_same_base_st(services))
    assert _told(services, ev.evt_reservePair_same_base) == [], "второе сообщение о той же паре"
    for k in [k for k in services.__dict__ if k.startswith("_rsv_same_line")]:
        services.__dict__.pop(k)                              # перезапуск процесса: память пуста, отметка — у пары
    services.reserve_st_in(_same_base_st(services))
    assert _told(services, ev.evt_reservePair_same_base) == [], "после перезапуска о той же паре сказано снова"
    with_mark = card.card_text(services.reserve_card_data())
    services.reserve_st_in(_st(jrn={"mine": {"line": "DUMMY-other-line"}}))
    assert services.reserve_peer_state().get("same_base") is False
    assert card.card_text(services.reserve_card_data()) != with_mark, "карточка не различает пару на одной линии базы"


def test_a_pair_on_different_base_lines_says_nothing(services, paired):
    from awgbot.proto import events as ev
    from tests import eventkit
    notes = services.reserve_st_in(_st(jrn={"mine": {"line": "DUMMY-other-line"}}))
    assert eventkit.of(notes, ev.evt_reservePair_same_base) == [] == _told(services, ev.evt_reservePair_same_base)
    assert not services.reserve_peer_state().get("same_base")
    services.reserve_st_in(_st())
    assert _told(services, ev.evt_reservePair_same_base) == [], "линии нет в st — не «одна»"
