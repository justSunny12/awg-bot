"""Действия модуля маршрутизации, открытые боту, и реакция модуля настроек на выключатель доступа.

- выключатель доступа (`app.routing.enabled`), записанный операцией модуля настроек, сводит наборы
  реакцией модуля, которому ключ принадлежит, — после записи, на каждую запись ключа; чужой ключ
  реакции не зовёт; отказ реакции записанного не отменяет; отказ записи реакцию не зовёт;
- замер шлюза при включении: слотов нет или обвязка не работает — замерять нечего (`None`); иначе —
  вердикт зонда активного слота, его номер и имя для человека; имени не узнать — пусто, а вердикт
  всё равно есть; вердикт не из договора — «не отвечает»;
- выдача разрешения с `notify` говорит адресатам событиями в теле — тем же, кому прежний путь;
  без `notify` — молчит (поведение вызова с провода прежнее); профиль с тем же флагом — без слов;
- обновление списков «сейчас» — с принуждением (срок и выключатель не держат), ответ — число записей;
- переключение рукой: слот сняли, пока ждали замок, — «такого шлюза нет», а не «повтори позже».

Цена ошибки: включённый выключатель без сверки наборов — доступ «включён», а трафик идёт мимо до
такта; выдача, о которой никто не узнал, или узнал дважды; «обновить сейчас», который ничего не
скачивает между сроками; человеку «подожди» о слоте, которого уже нет.
"""
from __future__ import annotations

import pytest

from awgbot.agent.routing import model as m
from awgbot.agent.settings.files import Unwritable
from awgbot.agent.settings.ops import Settings
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from tests import eventkit
from tests.routingstand import PARTICIPANT, Stand

pytestmark = pytest.mark.unit

ON = "app.routing.enabled"


@pytest.fixture()
def st(tmp_path):
    s = Stand(tmp_path / "k.db")
    yield s
    s.close()


class _Conf:
    def __init__(self) -> None:
        self.data: dict[str, object] = {ON: False}
        self.broken = ""
        self.log: list[str] = []

    def read(self, key):
        return (key in self.data, self.data.get(key))

    def write(self, key, value):
        if self.broken:
            raise Unwritable(self.broken)
        self.log.append(f"write {key}")
        self.data[key] = value


# ── реакция на выключатель ───────────────────────────────────────────────────

def test_the_switch_written_by_the_settings_module_is_followed_by_its_reaction():
    conf = _Conf()
    s = Settings(conf=conf, reactions={ON: lambda: conf.log.append("react")})
    s.set(ON, "true")
    s.set(ON, "false")
    s.set(ON, "false")
    assert conf.log == [f"write {ON}", "react"] * 3, "реакция — после записи, на каждую запись ключа"


def test_another_key_and_a_refused_write_call_no_reaction():
    conf = _Conf()
    conf.data["app.routing.failover.enabled"] = True
    s = Settings(conf=conf, reactions={ON: lambda: conf.log.append("react")})
    s.set("app.routing.failover.enabled", "false")
    conf.broken = "файл сломан"
    with pytest.raises(ApiError):
        s.set(ON, "true")
    with pytest.raises(ApiError):
        s.set(ON, "maybe")
    assert "react" not in conf.log


def test_a_failed_reaction_keeps_the_written_value():
    conf = _Conf()

    def boom():
        raise RuntimeError("nft")
    got = Settings(conf=conf, reactions={ON: boom}).set(ON, "true")
    assert (got.kind, got.text) == ("bool", "true") and conf.data[ON] is True


def test_the_routing_reaction_reconciles_the_sets_to_the_new_value(st):
    st.profile(7, allowed=1)
    st.device(1, 7, routing_on=1)
    st.w.settings[ON] = False
    st.r.on_enabled()
    assert st.w.calls_of("marking")[-1] == ("marking", False), "выключенный доступ гасит разметку"
    assert st.w.calls_of("chain")[-1] == ("chain", []), "и снимает цепочку"
    st.w.settings[ON] = True
    st.r.on_enabled()
    assert st.w.calls_of("chain")[-1][1], "включённый — цепочка к наборам снова стоит"


# ── замер шлюза при включении ────────────────────────────────────────────────

def test_without_slots_or_a_working_plumbing_there_is_nothing_to_probe(st):
    assert st.r.probe() is None
    st.slot(1, preferred=1)
    st.w.available = False
    assert st.r.probe() is None


def test_the_probe_names_the_carrying_slot_and_its_verdict(st):
    st.slot(1, preferred=1)
    st.slot(2)
    st.w.probe[1] = "path"
    assert st.r.probe() == m.Probe(verdict="path", slot=1, name="slot-1", virtual=False)
    st.r.switch(2)
    st.w.probe[2] = "down"
    assert st.r.probe() == m.Probe(verdict="down", slot=2, name="slot-2", virtual=False)


def test_a_name_that_cannot_be_read_does_not_silence_the_verdict(st, monkeypatch):
    st.slot(1, preferred=1)
    st.w.probe[1] = "down"

    def boom(gw):
        raise RuntimeError("нет устройства")
    monkeypatch.setattr(st.ports.slots, "display", boom)
    assert st.r.probe() == m.Probe(verdict="down", slot=0, name="", virtual=False)


def test_a_verdict_outside_the_contract_is_down(st):
    st.slot(1, preferred=1)
    st.w.probe[1] = "weird"
    assert st.r.probe().verdict == "down"


# ── выдача разрешения ────────────────────────────────────────────────────────

def test_the_grant_with_notify_tells_the_owner_and_the_holder_in_its_body(st):
    st.profile(7, tg=70)
    st.profile(8, tg=80)
    st.device(2, 7, holder_client_id=8, holder_tg_id=80)
    for allowed, kind in ((True, ev.evt_regionalRouting_access_granted), (False, ev.evt_regionalRouting_access_revoked)):
        tells = st.r.profiles_put([7], allowed, True)
        assert sorted(t.to for t in tells) == [7, 8], "ответ «кому сказать» — прежний"
        said = eventkit.take(st)
        assert [(e.kind, e.role, e.pid) for e in said] == [(kind, "user", PARTICIPANT + 7),
                                                           (kind, "holder", PARTICIPANT + 8)]
        assert all(e.fields == {"profile": {"id": 7, "name": "P7"}} for e in said), said


def test_the_grant_with_notify_says_nothing_when_the_flag_is_already_so(st):
    st.profile(7, allowed=1, tg=70)
    assert st.r.profiles_put([7], True, True) == []
    assert eventkit.queued(st) == []


def test_the_grant_without_notify_stays_silent(st):
    st.profile(7, tg=70)
    st.r.profiles_put([7], True)
    assert eventkit.queued(st) == []


# ── списки сейчас ────────────────────────────────────────────────────────────

def test_lists_now_are_forced_and_answer_the_count(st, monkeypatch):
    seen: list[bool] = []
    monkeypatch.setattr(st.r, "routing_update_lists", lambda force=False: seen.append(force) or 41200)
    assert st.r.lists_refresh(True) == 41200
    assert st.r.lists_refresh() == 41200
    assert seen == [True, False], "без принуждения — как такт"


# ── переключение рукой ───────────────────────────────────────────────────────

def test_a_slot_removed_while_waiting_for_the_lock_is_gone_not_busy(st, monkeypatch):
    st.slot(1, preferred=1)
    st.slot(2)

    def removed(slot_id, *, manual, wait=False):
        del st.w.slots[2]
        from awgbot.agent.kernel.transit import ServiceError
        raise ServiceError("Такого шлюза нет")
    monkeypatch.setattr(st.r, "gateway_switch", removed)
    with pytest.raises(ApiError) as e:
        st.r.switch(2)
    assert (e.value.name, e.value.data["why"]) == ("failed", m.NO_SLOT)
