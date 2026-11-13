"""Проверка входа (проба фильтра) со стороны бота: запись в базе, исходы,
настройки — и как о ней узнаёт чат (сервисы).

Цена ошибки:
- настройки, записанные до подтверждения, — сверка бота вернёт непроверенный
  фильтр следующим тактом, даже после отката, и запрёт вход насовсем;
- подтверждение после конца пробы — «фильтр включён» по таблице, которую
  никто не проверял;
- кнопка прошлой проверки, откатившая новую, — человек теряет проверку,
  которую сейчас ведёт;
- исход, не дошедший до чата, или дошедший дважды, — висит кнопка отката к
  тому, чего уже нет, или ложная тревога.

Core — подставной на уровне фасада `nftguard` (идущая проба и её срок),
база — настоящая, настройки — в памяти.
"""
from __future__ import annotations

import json
import time
import types

import pytest

from awgbot.domain import fwtrial
from awgbot.infra import nftguard
from awgbot.proto import events as ev
from tests import eventkit

pytestmark = pytest.mark.integration


class _Core:
    """Таблица файервола со слов core: идущая проба и её срок, постановки
    принятой. Другая принятая при идущей пробе снимает пробу — как в core."""

    def __init__(self):
        self.left = 0
        self.tries: list = []
        self.applied: list = []
        self.ends = 0
        self.refuse: Exception | None = None

    def try_apply(self, spec, seconds):
        self.tries.append((spec, seconds))
        if not self.left:
            self.left = int(seconds)

    def try_left(self):
        if self.refuse is not None:
            raise self.refuse
        return self.left

    def try_end(self):
        self.ends += 1
        had, self.left = bool(self.left), 0
        return had

    def apply(self, spec):
        self.applied.append(spec)
        self.left = 0
        return True

    def remove(self, transit_links=()):
        self.left = 0
        return ["фильтр снят, выход пользователей в интернет (NAT) оставлен"]


@pytest.fixture()
def world(db, monkeypatch):
    from awgbot.common import settings
    store = {"app.firewall.enabled": False, "app.firewall.ssh_allow": []}
    monkeypatch.setattr(settings, "get", lambda k, d=None: store.get(k, d))
    monkeypatch.setattr(settings, "get_bool", lambda k, d=False: bool(store.get(k, d)))
    monkeypatch.setattr(settings, "set_value", lambda k, v: store.__setitem__(k, v) or [k])
    monkeypatch.setattr(nftguard, "enabled", lambda: bool(store["app.firewall.enabled"]))

    def build_spec(admin_ips, channel_extra=(), transit_links=(), *, ssh_allow=None, filter=None):
        allow = list(ssh_allow if ssh_allow is not None else store["app.firewall.ssh_allow"])
        return nftguard.GuardSpec(ssh_port=22, ssh_allow4=allow,
                                  filter=bool(store["app.firewall.enabled"]) if filter is None else bool(filter))
    monkeypatch.setattr(nftguard, "build_spec", build_spec)
    monkeypatch.setattr(nftguard, "wan_ifaces", lambda: [])
    core = _Core()
    _port(monkeypatch, core)
    return types.SimpleNamespace(db=db, store=store, core=core)


def _view(spec):
    """Таблица со слов порта — тем, что сверяют тесты: фильтр и список входа."""
    return types.SimpleNamespace(filter=bool(spec.filter), ssh_allow4=list(spec.ssh_allow4))


def _port(monkeypatch, core):
    """Порт службы хоста модуля файервола — над подставной таблицей `core`."""
    from awgbot.agent.firewall.ops import Refused
    from awgbot.core.fw.model import HostPut, HostState
    from awgbot.domain.services import agentports_firewall

    def host_put(self, spec):
        had = core.left > 0
        core.apply(_view(spec))
        return HostPut(changed=True, try_ended=had)

    def host_state(self):
        try:
            left = core.try_left()
        except nftguard.GuardError:
            raise Refused("unavailable", "", "", "host_state") from None
        return HostState(table=True, accepted=True, in_file=True, nat=True, try_left=left)
    monkeypatch.setattr(agentports_firewall._Core, "host_put", host_put)
    monkeypatch.setattr(agentports_firewall._Core, "host_try", lambda self, spec, s: core.try_apply(_view(spec), s))
    monkeypatch.setattr(agentports_firewall._Core, "host_try_end", lambda self: core.try_end())
    monkeypatch.setattr(agentports_firewall._Core, "host_state", host_state)


def _refuse_put(monkeypatch):
    """Служба хоста не принимает таблицу (не отвечает)."""
    from awgbot.agent.firewall.ops import Refused
    from awgbot.domain.services import agentports_firewall

    def refuse(self, spec):
        raise Refused("unavailable", "", "", "host_put")
    monkeypatch.setattr(agentports_firewall._Core, "host_put", refuse)


BY = {"channel": "ssh", "user": "admin"}
BOT_HEAD = ("Изменения в списке адресов, которым разрешён SSH-доступ к серверу, <b>не применены</b> — "
            "отмена из бота\n\n")


def _start(w, allow=("203.0.113.7/32",), seconds=180):
    return fwtrial.start(w.db, list(allow), seconds, ["10.8.1.2"], by=BY)


def _age(w, *, past: bool):
    """Проба кончилась в core; `past` — и срок записи вышел (иначе её сняли раньше)."""
    w.core.left = 0
    rec = fwtrial.current(w.db)
    rec["until"] = time.time() + (-30 if past else 120)
    w.db.set_state(fwtrial.KEY, json.dumps(rec))


# ── начало ───────────────────────────────────────────────────────────────────

def test_start_puts_a_trial_and_changes_no_settings(world):
    rec = _start(world, seconds=180)
    assert world.store == {"app.firewall.enabled": False, "app.firewall.ssh_allow": []}, \
        "настройки до подтверждения не меняются"
    (spec, seconds), = world.core.tries
    assert spec.filter is True and spec.ssh_allow4 == ["203.0.113.7/32"] and seconds == 180
    assert rec["id"] == 1 and rec["seconds"] == 180 and abs(rec["until"] - (time.time() + 180)) < 5
    assert rec["allow"] == ["203.0.113.7/32"] and rec["was"] is None and rec["kind"] == "on"
    assert rec["base"] == [] and rec["by"] == BY and rec["msg"] == 0
    assert fwtrial.current(world.db) == rec


def test_a_trial_with_the_filter_on_remembers_the_list(world):
    world.store.update({"app.firewall.enabled": True, "app.firewall.ssh_allow": ["203.0.113.7/32", "198.51.100.9/32"]})
    rec = _start(world, allow=["203.0.113.7/32"])
    assert rec["was"] == ["203.0.113.7/32", "198.51.100.9/32"] and rec["kind"] == "list"
    assert rec["base"] == rec["was"]


def test_a_second_trial_while_one_runs_is_busy(world):
    _start(world)
    with pytest.raises(fwtrial.TrialBusy):
        _start(world, allow=["198.51.100.9/32"])
    assert len(world.core.tries) == 1 and fwtrial.current(world.db)["allow"] == ["203.0.113.7/32"]


def test_a_stale_record_is_closed_and_the_next_trial_gets_the_next_number(world):
    _start(world)
    _age(world, past=True)
    rec = _start(world, allow=["198.51.100.9/32"])
    assert rec["id"] == 2
    assert fwtrial.last(world.db)["id"] == 1 and fwtrial.last(world.db)["outcome"] == fwtrial.EXPIRED


def test_attach_remembers_the_message_of_this_trial_only(world):
    rec = _start(world)
    fwtrial.attach(world.db, {"id": 99}, 777)
    assert fwtrial.current(world.db)["msg"] == 0, "сообщение чужой пробы приписано идущей"
    fwtrial.attach(world.db, rec, 555)
    assert fwtrial.current(world.db)["msg"] == 555


def test_a_core_refusal_leaves_no_record(world, monkeypatch):
    from awgbot.agent.firewall.ops import Refused
    from awgbot.domain.services import agentports_firewall

    def refuse(self, spec, seconds):
        raise Refused("unavailable", "", "", "host_try")
    monkeypatch.setattr(agentports_firewall._Core, "host_try", refuse)
    with pytest.raises(nftguard.GuardError):
        _start(world)
    assert fwtrial.current(world.db) is None


# ── подтверждение ────────────────────────────────────────────────────────────

def test_confirm_while_running_writes_the_settings_and_accepts_the_table(world):
    _start(world)
    outcome, rec = fwtrial.confirm(world.db, ["10.8.1.2"])
    assert outcome == fwtrial.CONFIRMED and rec["id"] == 1
    assert world.store == {"app.firewall.enabled": True, "app.firewall.ssh_allow": ["203.0.113.7/32"]}
    (spec,) = world.core.applied
    assert spec.filter is True and spec.ssh_allow4 == ["203.0.113.7/32"], "принята та же таблица, что пробовали"
    assert world.core.left == 0 and fwtrial.current(world.db) is None
    done = fwtrial.last(world.db)
    assert done["outcome"] == fwtrial.CONFIRMED and done["now"] == ["203.0.113.7/32"]


@pytest.mark.parametrize("was", [(False, []), (True, ["198.51.100.9/32"])], ids=["off", "list"])
def test_a_refused_accept_on_confirm_gives_the_settings_back_and_keeps_the_trial(world, monkeypatch, was):
    """Core не принял таблицу при подтверждении: настройки не должны говорить
    «фильтр включён» с новым списком — иначе сверка бота следующим тактом
    поставила бы непроверенный фильтр принятым. Проба идёт дальше (срок у core),
    запись на месте — подтверждение можно повторить, а отказ дошёл до человека."""
    enabled, allow = was
    world.store.update({"app.firewall.enabled": enabled, "app.firewall.ssh_allow": list(allow)})
    _start(world, allow=["203.0.113.7/32"])
    before = fwtrial.current(world.db)

    _refuse_put(monkeypatch)
    with pytest.raises(nftguard.GuardError, match="не отвечает"):
        fwtrial.confirm(world.db, ["10.8.1.2"])
    assert world.store == {"app.firewall.enabled": enabled, "app.firewall.ssh_allow": allow}, \
        "настройки остались от непринятого подтверждения"
    assert fwtrial.current(world.db) == before, "запись пробы закрыта или испорчена отказом"
    assert fwtrial.last(world.db) is None, "отказ записан исходом пробы"
    assert world.core.left > 0 and world.core.ends == 0, "проба снята, хотя таблица не принята"


def test_confirm_after_a_refused_accept_goes_through(world, monkeypatch):
    """Повтор подтверждения после отказа core проходит как первое: настройки
    записаны, таблица принята, запись закрыта исходом `confirmed`."""
    _start(world, allow=["203.0.113.7/32"])
    _refuse_put(monkeypatch)
    with pytest.raises(nftguard.GuardError):
        fwtrial.confirm(world.db, ["10.8.1.2"])
    _port(monkeypatch, world.core)
    outcome, rec = fwtrial.confirm(world.db, ["10.8.1.2"])
    assert outcome == fwtrial.CONFIRMED and rec["id"] == 1
    assert world.store == {"app.firewall.enabled": True, "app.firewall.ssh_allow": ["203.0.113.7/32"]}
    (spec,) = world.core.applied
    assert spec.filter is True and spec.ssh_allow4 == ["203.0.113.7/32"]
    assert fwtrial.current(world.db) is None and fwtrial.last(world.db)["outcome"] == fwtrial.CONFIRMED


@pytest.mark.parametrize("past, want", [(True, fwtrial.EXPIRED), (False, fwtrial.CUT)], ids=["expired", "cut"])
def test_confirm_after_the_end_changes_nothing(world, past, want):
    world.store.update({"app.firewall.enabled": True, "app.firewall.ssh_allow": ["198.51.100.9/32"]})
    _start(world)
    _age(world, past=past)
    outcome, rec = fwtrial.confirm(world.db, ["10.8.1.2"])
    assert outcome == want and rec["id"] == 1
    assert world.store == {"app.firewall.enabled": True, "app.firewall.ssh_allow": ["198.51.100.9/32"]}
    assert world.core.applied == [] and fwtrial.current(world.db) is None


def test_confirm_without_a_trial_is_none(world):
    assert fwtrial.confirm(world.db, []) == (fwtrial.NONE, None)
    assert world.store["app.firewall.enabled"] is False and world.core.applied == []


def test_confirm_after_the_list_was_edited_meanwhile_is_cut(world):
    """Адрес добавили из чата в окне пробы (фильтр выключен — таблицу это не
    задело, и core пробу не снял): подтверждение записало бы пробуемый список
    поверх той правки. Проба снимается, правка из чата остаётся."""
    _start(world)
    world.store["app.firewall.ssh_allow"] = ["192.0.2.1/32"]
    outcome, _rec = fwtrial.confirm(world.db, ["10.8.1.2"])
    assert outcome == fwtrial.CUT
    assert world.store == {"app.firewall.enabled": False, "app.firewall.ssh_allow": ["192.0.2.1/32"]}
    assert world.core.ends == 1 and world.core.left == 0 and world.core.applied == []


def test_a_record_without_base_is_confirmed_without_that_check(world):
    """Запись прежнего вида (без `base`) — подтверждается как прежде."""
    _start(world)
    rec = fwtrial.current(world.db)
    del rec["base"]
    world.db.set_state(fwtrial.KEY, json.dumps(rec))
    world.store["app.firewall.ssh_allow"] = ["192.0.2.1/32"]
    assert fwtrial.confirm(world.db, [])[0] == fwtrial.CONFIRMED
    assert world.store["app.firewall.ssh_allow"] == ["203.0.113.7/32"]


# ── откат ────────────────────────────────────────────────────────────────────

def test_rollback_ends_the_trial_and_changes_no_settings(world):
    _start(world)
    outcome, rec = fwtrial.rollback(world.db, 1)
    assert outcome == fwtrial.ROLLED and world.core.ends == 1 and world.core.left == 0
    assert world.store == {"app.firewall.enabled": False, "app.firewall.ssh_allow": []}
    assert not fwtrial.announced(rec), "проба кончилась этим вызовом — её итог ещё не сообщён"
    assert fwtrial.last(world.db)["outcome"] == fwtrial.ROLLED and fwtrial.last(world.db)["now"] is None
    assert "ended_by" not in fwtrial.last(world.db), "кто отменил, не назван — в записи его нет"


@pytest.mark.parametrize("by", [{"channel": "bot"}, {"channel": "ssh", "user": "admin"}], ids=["bot", "terminal"])
def test_rollback_keeps_who_cancelled_in_the_outcome_record(world, by):
    _start(world)
    outcome, rec = fwtrial.rollback(world.db, 1, by=by)
    assert outcome == fwtrial.ROLLED and rec["ended_by"] == by
    assert fwtrial.last(world.db)["ended_by"] == by and fwtrial.last(world.db)["by"] == BY, "начавший — прежний"
    by["channel"] = "other"
    assert fwtrial.last(world.db)["ended_by"]["channel"] != "other"


def test_a_late_rollback_does_not_rename_who_ended_the_trial(world):
    """Проба уже кончилась: повторная кнопка с другим каналом её запись не трогает."""
    _start(world)
    fwtrial.rollback(world.db, 1, by={"channel": "ssh", "user": "admin"})
    outcome, rec = fwtrial.rollback(world.db, 1, by={"channel": "bot"})
    assert outcome == fwtrial.ROLLED and fwtrial.announced(rec)
    assert rec["ended_by"] == {"channel": "ssh", "user": "admin"} == fwtrial.last(world.db)["ended_by"]


def test_rollback_after_the_term_is_not_a_cancellation(world):
    """Срок вышел раньше нажатия: исход — «не получено подтверждение», отменившего в записи нет."""
    _start(world)
    _age(world, past=True)
    outcome, rec = fwtrial.rollback(world.db, 1, by={"channel": "bot"})
    assert outcome == fwtrial.EXPIRED and "ended_by" not in rec and "ended_by" not in fwtrial.last(world.db)


def test_the_button_of_a_previous_trial_does_not_touch_the_running_one(world):
    _start(world)
    fwtrial.rollback(world.db, 1)
    _start(world, allow=["198.51.100.9/32"])
    outcome, rec = fwtrial.rollback(world.db, 1)
    assert outcome == fwtrial.ROLLED and rec["id"] == 1 and fwtrial.announced(rec), "исход прошлой — как был"
    assert fwtrial.current(world.db)["id"] == 2 and world.core.left > 0 and world.core.ends == 1, \
        "кнопка прошлой проверки откатила новую"


def test_rollback_after_confirm_rolls_nothing_back(world):
    _start(world)
    fwtrial.confirm(world.db, [])
    outcome, rec = fwtrial.rollback(world.db, 1)
    assert outcome == fwtrial.CONFIRMED and fwtrial.announced(rec)
    assert world.store == {"app.firewall.enabled": True, "app.firewall.ssh_allow": ["203.0.113.7/32"]}


def test_rollback_of_an_unknown_number_and_without_anything_is_none(world):
    assert fwtrial.rollback(world.db) == (fwtrial.NONE, None)
    _start(world)
    assert fwtrial.rollback(world.db, 9) == (fwtrial.NONE, None)
    assert world.core.left > 0


def test_rollback_after_the_term_tells_the_real_outcome(world):
    _start(world)
    _age(world, past=True)
    outcome, rec = fwtrial.rollback(world.db, 1)
    assert outcome == fwtrial.EXPIRED and not fwtrial.announced(rec) and world.core.ends == 0


def test_announced_is_true_for_nothing():
    assert fwtrial.announced(None) is True


def test_cancel_ends_only_a_running_trial(world):
    assert fwtrial.cancel(world.db) is None
    _start(world)
    fwtrial.rollback(world.db, 1)
    assert fwtrial.cancel(world.db) is None, "прошлую пробу выключение фильтра не вспоминает"
    _start(world)
    outcome, rec = fwtrial.cancel(world.db)
    assert outcome == fwtrial.ROLLED and rec["id"] == 2 and fwtrial.current(world.db) is None
    assert "ended_by" not in rec and world.core.ends == 2


@pytest.mark.parametrize("by", [{"channel": "bot"}, {"channel": "ssh", "user": "admin"}], ids=["bot", "terminal"])
def test_cancel_keeps_who_switched_the_filter_off(world, by):
    _start(world)
    outcome, rec = fwtrial.cancel(world.db, by=by)
    assert outcome == fwtrial.ROLLED and world.core.left == 0
    assert rec["ended_by"] == by == fwtrial.last(world.db)["ended_by"]


def test_cancel_after_the_term_still_names_who_switched_the_filter_off(world):
    """Срок вышел, такт ещё не сказал: исход по факту, а сообщение о выключении
    фильтра называет выключившего."""
    _start(world)
    _age(world, past=True)
    outcome, rec = fwtrial.cancel(world.db, by={"channel": "bot"})
    assert outcome == fwtrial.EXPIRED and world.core.ends == 0
    assert rec["ended_by"] == {"channel": "bot"} and fwtrial.current(world.db) is None


# ── такт ─────────────────────────────────────────────────────────────────────

def test_poll_is_quiet_while_the_trial_runs_and_without_one(world):
    assert fwtrial.poll(world.db) is None
    _start(world)
    assert fwtrial.poll(world.db) is None


@pytest.mark.parametrize("past, want", [(True, fwtrial.EXPIRED), (False, fwtrial.CUT)], ids=["expired", "cut"])
def test_poll_tells_the_end_once(world, past, want):
    _start(world)
    _age(world, past=past)
    outcome, rec = fwtrial.poll(world.db)
    assert outcome == want and rec["id"] == 1
    assert fwtrial.poll(world.db) is None, "тот же исход — второй раз"


# ── сервисы: что узнаёт чат ─────────────────────────────────────────────────

@pytest.fixture()
def svc(services, world, monkeypatch):
    monkeypatch.setattr(services, "gateway_transit_links", lambda: [])
    monkeypatch.setattr(services, "_smb_tunnel_follow", lambda: None)
    return services


def _msg(w, n=555):
    fwtrial.attach(w.db, fwtrial.current(w.db), n)


def test_disabling_during_a_trial_reports_it_on_the_next_tick_once(svc, world):
    """Фильтр выключили кнопкой в окне проверки: её сообщение с кнопкой отката
    должно уйти — ближайший такт отдаёт итог с его номером, ровно один раз."""
    world.store.update({"app.firewall.enabled": True, "app.firewall.ssh_allow": ["198.51.100.9/32"]})
    _start(world, allow=["203.0.113.7/32", "198.51.100.9/32"])
    _msg(world)
    svc.firewall_disable()
    assert world.core.left == 0 and world.store["app.firewall.enabled"] is False
    assert eventkit.queued(svc) == [], "итог выпущен до такта"
    done = svc.firewall_trial_tick()
    assert done == {"msg": 555}
    [event] = eventkit.queued(svc, ev.evt_firewall_rolled_back)
    assert (event.variant, event.urgency) == ("cancelled", "critical")
    # фильтр выключен — «возвращён доступ со всех адресов», не прежний список: поля `returned` нет
    assert event.fields == {"trial": 1, "ended_by": "bot"}, event.fields
    assert svc.firewall_trial_tick() is None, "выпущенный итог такт отдал снова"
    assert eventkit.queued(svc) == [event]


def test_disabling_without_a_trial_reports_nothing(svc, world):
    world.store["app.firewall.enabled"] = True
    svc.firewall_disable()
    assert svc.firewall_trial_tick() is None


def test_disabling_after_a_finished_trial_does_not_repeat_its_outcome(svc, world):
    _start(world)
    _msg(world)
    fwtrial.confirm(world.db, [])
    svc.firewall_disable()
    assert svc.firewall_trial_tick() is None


def test_the_tick_reports_an_expired_trial_with_its_message(svc, world):
    _start(world)
    _msg(world, 777)
    assert svc.firewall_trial_tick() is None, "проба идёт — сообщать не о чем"
    _age(world, past=True)
    done = svc.firewall_trial_tick()
    assert done == {"msg": 777}, done
    [event] = eventkit.queued(svc, ev.evt_firewall_rolled_back)
    assert (event.variant, event.urgency, event.fields) == ("expired", "critical", {"trial": 1}), event
    assert eventkit.ack(svc, event, "failed_network")
    again = svc.firewall_trial_tick()
    assert again == {"msg": 777}, "итог не доставлен — такт отдаёт его снова (убрать сообщение о начале)"
    assert eventkit.queued(svc) == [event], "повтор такта — вторым событием"
    assert eventkit.ack(svc, event)                # доставлен в чат — итог сказан
    assert svc.firewall_trial_tick() is None


def test_the_tick_survives_a_silent_core(svc, world):
    _start(world)
    world.core.refuse = nftguard.GuardError("служба хоста не отвечает")
    assert svc.firewall_trial_tick() is None
    assert fwtrial.current(world.db) is not None, "core молчит — запись цела, исход узнаем потом"


def test_the_tick_of_the_guest_instance_says_nothing_and_asks_no_core(svc, world, monkeypatch):
    """Гостевой экземпляр файервол хоста не ведёт: его такт не спрашивает core
    (в зоне его нет — каждый такт ждал бы сокет) и не сообщает чужих итогов."""
    from awgbot.common import config
    from awgbot.domain.services.reserve import guest as guest_svc
    _start(world)
    _age(world, past=True)
    world.core.refuse = AssertionError("гость спросил core о пробе")
    monkeypatch.setattr(config, "GUEST", True)
    assert svc.firewall_trial_tick() is None
    assert fwtrial.current(world.db) is not None, "гость закрыл запись пробы хоста"
    assert "firewall_trial_rollback" in guest_svc.HOST_ONLY, "кнопка отката у гостя дошла бы до core"


def test_the_rollback_button_while_the_trial_runs(svc, world):
    _start(world)
    done = svc.firewall_trial_rollback(1)
    assert done["rolled"] is True and done["loud"] is True and done["toast"] == "Изменения отменены"
    assert done["text"] == BOT_HEAD + "Возвращён доступ со всех адресов" and world.core.left == 0
    assert fwtrial.last(world.db)["ended_by"] == {"channel": "bot"}


def test_the_rollback_button_after_confirm_is_quiet(svc, world):
    _start(world)
    fwtrial.confirm(world.db, [])
    done = svc.firewall_trial_rollback(1)
    assert done["rolled"] is False and done["loud"] is False
    assert done["text"].startswith("<b>Изменён ") and world.store["app.firewall.enabled"] is True


def test_the_rollback_button_after_an_unreported_end_is_loud(svc, world):
    _start(world)
    _age(world, past=True)
    done = svc.firewall_trial_rollback(1)
    assert done["rolled"] is False and done["loud"] is True and "не получено подтверждение" in done["text"]


def test_a_button_without_a_number_touches_nothing(svc, world):
    """Кнопка под сообщением прежнего выпуска (без номера проверки) не должна
    откатывать проверку, которую сейчас ведут из терминала."""
    _start(world)
    done = svc.firewall_trial_rollback(0)
    assert done == {"rolled": False, "loud": False, "toast": "Проверка входа уже завершена", "text": ""}
    assert world.core.left > 0 and fwtrial.current(world.db) is not None


# ── «✅ Подтвердить» из чата ──────────────────────────────────────────────────

@pytest.fixture()
def follow(svc, monkeypatch):
    """Сколько раз «SMB в туннеле» подтянули за фильтром."""
    calls: list = []
    monkeypatch.setattr(svc, "_smb_tunnel_follow", lambda: calls.append(1))
    return calls


def test_the_confirm_button_while_the_trial_runs_writes_the_settings(svc, world, follow, monkeypatch):
    """Кнопка в чате — то же, что `awg-bot firewall confirm`: настройки записаны,
    принята та же таблица, что пробовали, запись закрыта. Не запишись настройки —
    сверка бота следующим тактом вернула бы прежнее, и подтверждённое в чате
    молча пропало бы."""
    seen: list = []                 # (ключ, «правка чужая?») — в момент записи
    from awgbot.common import settings
    store = world.store
    monkeypatch.setattr(settings, "set_value",
                        lambda k, v: seen.append((k, svc.firewall_settings_changed_externally()))
                        or store.__setitem__(k, v) or [k])
    _start(world)
    done = svc.firewall_trial_confirm(1)
    assert done["confirmed"] is True and done["loud"] is True, done
    assert done["toast"] == "Изменения подтверждены"
    assert done["text"].startswith("<b>Изменён ") and "203.0.113.7/32" in done["text"], done["text"]
    assert world.store == {"app.firewall.enabled": True, "app.firewall.ssh_allow": ["203.0.113.7/32"]}
    (spec,) = world.core.applied
    assert spec.filter is True and spec.ssh_allow4 == ["203.0.113.7/32"], "принята не та таблица, что пробовали"
    assert world.core.left == 0 and fwtrial.current(world.db) is None
    assert fwtrial.last(world.db)["outcome"] == fwtrial.CONFIRMED
    assert follow == [1], "«SMB в туннеле» не подтянут за включённым фильтром"
    assert seen and all(not ext for _k, ext in seen), \
        f"правка настроек из подтверждения выглядит чужой — хук поставил бы таблицу второй раз: {seen}"


@pytest.mark.parametrize("trial_id", [0, 9], ids=["no-number", "foreign-number"])
def test_a_confirm_button_without_this_trials_number_confirms_nothing(svc, world, follow, trial_id):
    """Кнопка без номера (сообщение прежнего выпуска) или с номером, которого
    нет, не подтверждает идущую проверку: человек мог вести её из терминала и
    ещё не проверить вход — подтверди её чужая кнопка, непроверенный фильтр
    стал бы принятым."""
    _start(world)
    before = fwtrial.current(world.db)
    done = svc.firewall_trial_confirm(trial_id)
    assert done == {"confirmed": False, "loud": False, "toast": "Проверка входа уже завершена", "text": ""}, done
    assert fwtrial.current(world.db) == before and world.core.left > 0, "идущую проверку тронули"
    assert world.store == {"app.firewall.enabled": False, "app.firewall.ssh_allow": []}
    assert world.core.applied == [] and follow == []


def test_the_confirm_button_without_any_trial_is_quiet(svc, world, follow):
    done = svc.firewall_trial_confirm(1)
    assert done == {"confirmed": False, "loud": False, "toast": "Проверка входа уже завершена", "text": ""}, done
    assert world.core.applied == [] and world.store["app.firewall.enabled"] is False


def test_the_confirm_button_of_a_finished_trial_tells_its_outcome_quietly(svc, world, follow):
    """Проверку подтвердили в терминале, а под сообщением ещё висит кнопка: её
    нажатие ничего не меняет и не шумит второй раз — сообщение тихо правится
    тем, чем проверка кончилась."""
    _start(world)
    fwtrial.confirm(world.db, [])
    applied = list(world.core.applied)
    done = svc.firewall_trial_confirm(1)
    assert done["confirmed"] is False and done["loud"] is False, done
    assert done["toast"] == "Проверка входа уже завершена"
    assert done["text"].startswith("<b>Изменён "), "итог прошлой проверки — не тот, каким она кончилась"
    assert world.core.applied == applied and follow == [], "подтверждение повторилось"


def test_the_confirm_button_of_a_previous_trial_does_not_touch_the_running_one(svc, world, follow):
    """Кнопка первой проверки (откатанной), нажатая во время второй, говорит
    итог первой и не подтверждает вторую."""
    _start(world)
    fwtrial.rollback(world.db, 1)
    _start(world, allow=["198.51.100.9/32"])
    done = svc.firewall_trial_confirm(1)
    assert done["confirmed"] is False and done["loud"] is False, done
    assert "<b>не применены</b> — отмена\n" in done["text"], done["text"]
    assert fwtrial.current(world.db)["id"] == 2 and world.core.left > 0, "кнопка прошлой проверки задела новую"
    assert world.store["app.firewall.enabled"] is False and world.core.applied == []


@pytest.mark.parametrize("past, want, word", [(True, fwtrial.EXPIRED, "не получено подтверждение"),
                                              (False, fwtrial.CUT, "прервано другим действием")],
                         ids=["expired", "cut"])
def test_the_confirm_button_after_the_end_applies_nothing_and_says_so(svc, world, follow, past, want, word):
    """Срок вышел (или проверку сняла другая постановка), а такт ещё не сказал:
    нажатие ничего не включает — таблицу никто не проверял, — и итог ещё не
    сообщался, поэтому приходит со звуком."""
    world.store.update({"app.firewall.enabled": True, "app.firewall.ssh_allow": ["198.51.100.9/32"]})
    _start(world)
    _age(world, past=past)
    done = svc.firewall_trial_confirm(1)
    assert done["confirmed"] is False and done["loud"] is True, done
    assert done["toast"] == "Изменения не применены"
    assert word in done["text"], done["text"]
    assert world.store == {"app.firewall.enabled": True, "app.firewall.ssh_allow": ["198.51.100.9/32"]}
    assert world.core.applied == [] and fwtrial.last(world.db)["outcome"] == want
    assert follow == []
    assert svc.firewall_trial_tick() is None, "итог, отданный кнопкой, такт сообщил бы второй раз"


def test_the_confirm_button_after_the_list_was_edited_is_cut(svc, world, follow):
    """Адрес добавили из чата за время проверки: подтверждение записало бы
    пробуемый список поверх этой правки. Проверка снимается, правка остаётся."""
    _start(world)
    world.store["app.firewall.ssh_allow"] = ["192.0.2.1/32"]
    done = svc.firewall_trial_confirm(1)
    assert done["confirmed"] is False and done["loud"] is True and done["toast"] == "Изменения не применены"
    assert "прервано другим действием" in done["text"], done["text"]
    assert world.store == {"app.firewall.enabled": False, "app.firewall.ssh_allow": ["192.0.2.1/32"]}
    assert world.core.applied == [] and world.core.left == 0 and follow == []


def test_a_refused_accept_from_the_chat_is_a_service_error_and_the_trial_goes_on(svc, world, follow, monkeypatch):
    """Core не принял таблицу: человек должен увидеть отказ (ServiceError — текст
    в всплывашке), а не «подтверждено»; настройки — прежние, проверка идёт
    дальше, и повтор нажатия проходит."""
    from awgbot.domain.services import ServiceError
    _start(world)
    before = fwtrial.current(world.db)
    _refuse_put(monkeypatch)
    with pytest.raises(ServiceError, match="не отвечает"):
        svc.firewall_trial_confirm(1)
    assert world.store == {"app.firewall.enabled": False, "app.firewall.ssh_allow": []}, \
        "настройки остались от непринятого подтверждения"
    assert fwtrial.current(world.db) == before and world.core.left > 0, "отказ снял проверку"
    assert fwtrial.last(world.db) is None and follow == []
    _port(monkeypatch, world.core)
    done = svc.firewall_trial_confirm(1)
    assert done["confirmed"] is True and done["loud"] is True
    assert world.store["app.firewall.enabled"] is True and follow == [1]


def test_the_confirm_button_is_closed_to_the_guest_instance(svc, world):
    """Гостевой экземпляр файервол хоста не ведёт: подтверждение из его чата
    поставило бы таблицу на хосте, которым он не владеет."""
    from awgbot.domain.services import ServiceError
    from awgbot.domain.services.reserve import guest as guest_svc
    assert "firewall_trial_confirm" in guest_svc.HOST_ONLY
    _start(world)
    svc.guest_install_refusals()
    with pytest.raises(ServiceError):
        svc.firewall_trial_confirm(1)
    assert world.core.applied == [] and world.store["app.firewall.enabled"] is False
    assert fwtrial.current(world.db) is not None


# ── чат и терминал: одна проверка — одно подтверждение ──────────────────────

@pytest.fixture()
def term(svc, world, tmp_path, monkeypatch, capsys):
    """`awg-bot firewall …` к тому же агенту, что у бота, — через сокет с исполнителем для
    терминала (сообщения в чат шлёт он); чат — подставной."""
    from awgbot.agent import serve
    from awgbot.infra import tgsend
    from awgbot.proto.transport.inproc import InProc
    from awgbot.runtime import fwterm
    from tools import agentcli
    from tools import firewall as fw
    chat = types.SimpleNamespace(sends=[], retired=[], posts=[])
    monkeypatch.setattr(tgsend, "send", lambda text, buttons=None, chat_id=None: chat.sends.append(text) or True)
    monkeypatch.setattr(tgsend, "retire", lambda mid, chat_id=None: chat.retired.append(int(mid)) or True)
    monkeypatch.setattr(tgsend, "post", lambda text, buttons=None, chat_id=None: chat.posts.append(
        (text, list(buttons or []))) or 600 + len(chat.posts))
    monkeypatch.setattr(fw, "_ensure_nft", lambda: True)
    monkeypatch.setattr(fw, "cmd_status", lambda args, link=None: 0)
    monkeypatch.setattr(nftguard, "ufw_active", lambda: False)
    svc.ensure_admin_client()                            # терминал root — у администратора
    wire = InProc(serve.dispatcher(svc.agent, terminal=fwterm.terminal(svc)), client="cli", part="cli", via="agent")
    wire.hello()
    caller = agentcli.Keyed(wire, "/nonexistent/agent.sock", sleep=lambda s: None)

    def run(*argv):
        capsys.readouterr()
        rc = fw.main(list(argv), caller=caller)
        return rc, capsys.readouterr().out
    monkeypatch.setenv("SUDO_USER", "admin")
    return types.SimpleNamespace(run=run, chat=chat, user="admin")


def test_confirm_from_the_chat_then_from_the_terminal(svc, world, term):
    """Подтвердили кнопкой, потом по привычке командой: команда видит, что
    проверки нет, ничего не ставит второй раз и не шлёт в чат второй итог."""
    _start(world)
    _msg(world)
    assert svc.firewall_trial_confirm(1)["confirmed"] is True
    rc, out = term.run("confirm")
    assert "проверки входа нет — подтверждать нечего" in out, out
    assert "НЕ применены" not in out, "подтверждённое из чата терминал назвал неприменённым"
    assert rc == 0
    assert len(world.core.applied) == 1, "таблица поставлена второй раз"
    assert term.chat.sends == [] and term.chat.retired == [], "терминал прислал второй итог той же проверки"


def test_confirm_from_the_terminal_then_from_the_chat(svc, world, term):
    """Подтвердили командой — итог ушёл в чат, сообщение проверки убрано; кнопка
    под ним (если успели нажать) ничего не повторяет и не шумит."""
    _start(world)
    _msg(world)
    rc, out = term.run("confirm")
    assert rc == 0 and "вход подтверждён" in out, out
    assert len(term.chat.sends) == 1 and term.chat.retired == [555]
    done = svc.firewall_trial_confirm(1)
    assert done["confirmed"] is False and done["loud"] is False, done
    assert done["toast"] == "Проверка входа уже завершена"
    assert len(world.core.applied) == 1, "кнопка поставила таблицу второй раз"


def test_a_check_started_in_the_terminal_is_announced_by_the_service(svc, world, term):
    """Команда в Telegram не ходит: сообщение о начале пробы с кнопками её номера шлёт процесс
    службы, его номер — в записи пробы; кнопка подтверждения из чата подтверждает её."""
    from awgbot.runtime.fwterm import fw_cb
    rc, _out = term.run("setup", "--allow", "203.0.113.7", "--yes")
    assert rc == 0
    (_text, buttons), = term.chat.posts
    assert [b[1] for b in buttons[:2]] == [fw_cb("confirm", "1"), fw_cb("rollback", "1")]
    assert fwtrial.current(world.db)["msg"] == 601
    assert fwtrial.current(world.db)["by"] == {"channel": fwtrial.SSH, "user": term.user}
    assert svc.firewall_trial_confirm(1)["confirmed"] is True
    assert term.chat.retired == [], "итог кнопки убирает сообщение сам бот, а не служба сокета"


def test_an_outcome_the_bot_tick_is_delivering_is_not_sent_again_by_the_terminal(svc, world, term):
    """Итог прошлой пробы такт бота уже взял на доставку: начало новой пробы с терминала его
    второй раз не шлёт (у исполнителя сокета свой экземпляр модуля, аренда — не его)."""
    _start(world)
    _msg(world)
    _age(world, past=True)
    assert svc.firewall_trial_tick() is not None, "такт не взял итог"
    rc, _out = term.run("setup", "--allow", "198.51.100.9", "--yes")
    assert rc == 0 and term.chat.sends == [] and len(term.chat.posts) == 1


# ── номер проверки — в самом подтверждении ───────────────────────────────────
def test_confirm_with_another_trials_number_confirms_nothing(world):
    """Номер с кнопки сверяется в самом подтверждении: идёт другая проверка —
    `none`, ни настроек, ни принятой таблицы, идущая проверка цела. Иначе
    кнопка, сверенная до смены проверки, подтвердила бы непроверенный фильтр."""
    _start(world)
    before = fwtrial.current(world.db)
    assert fwtrial.confirm(world.db, ["10.8.1.2"], trial_id=7) == (fwtrial.NONE, None)
    assert fwtrial.current(world.db) == before and world.core.left > 0, "идущую проверку тронули"
    assert world.store == {"app.firewall.enabled": False, "app.firewall.ssh_allow": []}
    assert world.core.applied == [] and fwtrial.last(world.db) is None


@pytest.mark.parametrize("trial_id", [0, 1], ids=["terminal", "own-number"])
def test_confirm_with_its_own_number_or_from_the_terminal_goes_through(world, trial_id):
    _start(world)
    outcome, rec = fwtrial.confirm(world.db, ["10.8.1.2"], trial_id=trial_id)
    assert outcome == fwtrial.CONFIRMED and rec["id"] == 1, outcome
    assert world.store["app.firewall.enabled"] is True


def test_a_trial_replaced_while_the_button_waited_for_the_lock_is_not_confirmed(svc, world, follow, monkeypatch):
    """Кнопка проверки 1 сверила номер, а пока ждала замок правки настроек,
    проверку 1 откатили и началась 2 (из терминала). Подтверждение под замком
    видит чужую проверку: ответ — как у чужой кнопки, тихо; проверка 2 цела,
    ничего не записано и не принято."""
    import contextlib
    _start(world)
    real = svc._own_settings_change

    @contextlib.contextmanager
    def swap():
        fwtrial.rollback(world.db, 1)
        _start(world, allow=["198.51.100.9/32"])
        with real():
            yield
    monkeypatch.setattr(svc, "_own_settings_change", swap)
    done = svc.firewall_trial_confirm(1)
    assert done["confirmed"] is False and done["loud"] is False, done
    assert done["toast"] == "Проверка входа уже завершена", done
    cur = fwtrial.current(world.db)
    assert cur is not None and cur["id"] == 2 and world.core.left > 0, "смена проверки задела новую"
    assert world.store == {"app.firewall.enabled": False, "app.firewall.ssh_allow": []}, world.store
    assert world.core.applied == [] and follow == []
