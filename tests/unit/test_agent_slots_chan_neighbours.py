"""Канал конфигурации слотов и чужое состояние: ключ набора обновлений и запись настроек.

- Забывание слота (замена устройства, снятие) снимает состояние шлюза в наборе
  обновлений тем же вызовом, что и прежде, но руками модуля обновлений: ключ —
  его, канал зовёт соседа портом и своим хранилищем ключ не пишет. Порядок
  прежний: документ, ключи канала, затем набор; отказ соседа уходит вызывающему,
  как уходил отказ записи ключа, — после того как ключи канала уже сняты.
- «SMB в туннеле» операцией договора: отказ записи настроек — отказ договора с
  кодом и словами, тумблер и записи резолвера не тронуты; прежний метод отдаёт
  тот же отказ записи прежним исключением.

Цена ошибки: два хранилища пишут один ключ — модуль обновлений не знает, что его
состояние сняли, а сторож владения ключами молчит; отказ записи настроек,
ушедший по проводу внутренним сбоем, — клиент не отличит сломанный файл
настроек от сбоя агента.
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.slots import model as m
from awgbot.proto.errors import ApiError
from tests.slotschanstand import SettingsRefused, Stand
from awgbot.domain.services.gwchannel.common import chan

pytestmark = pytest.mark.unit


@pytest.fixture()
def st(tmp_path):
    stand = Stand(tmp_path / "chan.db")
    yield stand
    stand.close()


# ── ключ набора обновлений — у модуля обновлений ────────────────────────────

def test_forget_asks_the_updates_module_and_writes_no_fleet_key_itself(st):
    for k in ("gwupd_2", "gwlink_session_2", "gwcfg_gen_2", "gwupd_1"):
        st.chan.store.put(k, "1")
    own: list[str] = []
    put = st.chan.store.put

    def spy(key: str, value: str) -> bool:
        own.append(key)
        return put(key, value)
    st.chan.store.put = spy                              # type: ignore[method-assign]
    st.chan.forget(2)
    assert st.w.updates_forgot == [2], "состояние шлюза в наборе забыто одним вызовом соседа"
    assert st.raw("gwupd_2") == "" and st.raw("gwupd_1") == "1"
    assert not [k for k in own if k.startswith("gwupd")], "канал пишет ключ модуля обновлений сам"


def test_forget_asks_the_updates_module_last_and_its_refusal_goes_to_the_caller(st):
    for k in ("gwcfg_gen_2", "gwlink_session_2", "gwlink_snap_2"):
        st.chan.store.put(k, "1")
    seen: list[Any] = []

    def refuse(slot: int) -> None:
        seen.append([st.raw(k) for k in ("gwcfg_gen_2", "gwlink_session_2", "gwlink_snap_2")])
        raise RuntimeError("DUMMY")
    st.ports.updates.forget = refuse                     # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="DUMMY"):
        st.chan.forget(2)
    assert seen == [["", "", ""]], "набор — последним, после документа и ключей канала"


def test_the_previous_layer_forgets_the_fleet_state_through_the_updates_module(services, monkeypatch):
    services.agent.fleet.slot_set(1, {"id": "a1b2c3d4", "state": "lost"})
    services.agent.fleet.slot_set(2, {"id": "a1b2c3d4", "state": "lost"})
    asked: list[int] = []
    drop = services.agent.updates.slot_drop
    monkeypatch.setattr(services.agent.updates, "slot_drop", lambda slot: asked.append(slot) or drop(slot))
    services.gwlink_forget(1)
    assert asked == [1]
    assert services.fleet_slot(1) == {} and services.fleet_slot(2) != {}


class _Db:
    """База объекта без агента — словарь ключей."""

    def __init__(self) -> None:
        self.state: dict[str, str] = {}

    def get_state(self, key: str) -> str | None:
        return self.state.get(key)

    def set_state(self, key: str, value: str) -> bool:
        self.state[key] = value
        return True


def test_an_object_without_an_agent_forgets_the_fleet_state_by_its_own_base():
    """Объекту прежнего слоя без агента (заглушка базы сборщика эталонов провода)
    модуль обновлений не собирается: ключ набора снимает его база, как прежде."""
    from awgbot.domain.services import agentports_slots_chan

    class Obj:
        db = _Db()
    obj = Obj()
    obj.db.state.update({"gwupd_3": "1", "gwupd_4": "1", "gwlink_snap_3": "1"})
    agentports_slots_chan.standalone(obj).forget(3)
    assert (obj.db.state["gwupd_3"], obj.db.state["gwupd_4"], obj.db.state["gwlink_snap_3"]) == ("", "1", "")


# ── «SMB в туннеле»: отказ записи настроек ──────────────────────────────────

@pytest.mark.parametrize("was, turn", [(True, False), (False, True)])
def test_a_settings_write_refusal_is_a_contract_refusal_and_nothing_changes(st, was, turn):
    st.w.smb = was
    st.w.settings_refuse = "DUMMY: settings file is broken"
    st.w.calls.clear()
    with pytest.raises(ApiError) as e:
        st.chan.smb_tunnel_put(turn)
    assert (e.value.name, e.value.data) == ("failed", {"why": m.SMB, "detail": st.w.settings_refuse})
    assert st.w.smb is was, "тумблер прежний"
    assert st.w.calls == [], "записи резолвера администратора не тронуты"


def test_the_previous_layer_still_raises_the_settings_write_error_as_is(st):
    st.w.settings_refuse = "DUMMY"
    with pytest.raises(SettingsRefused):
        st.chan.smb.put(False)


def test_the_installation_port_names_the_settings_write_error_of_the_settings_module():
    from awgbot.common import settings
    from awgbot.domain.services import agentports_slots_chan
    assert agentports_slots_chan._Site().settings_error is settings.SettingsWriteError


def test_the_previous_method_raises_the_settings_write_error_and_the_contract_answers_by_code(services, monkeypatch):
    from awgbot.common import settings

    def broken(key: str, value: Any) -> None:
        raise settings.SettingsWriteError("DUMMY")
    monkeypatch.setattr(settings, "set_value", broken)
    with pytest.raises(settings.SettingsWriteError):
        chan(services).smb.put(False)
    with pytest.raises(ApiError) as e:
        services.agent.chan.smb_tunnel_put(False)
    assert e.value.data == {"why": m.SMB, "detail": "DUMMY"}
