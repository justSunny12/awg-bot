"""Выгрузка файлов настроек для частей пакета второму серверу: `files` (содержимое файлов раскладки как лежит) и
`broken` (что не разобралось); подписи — те, что ждёт узкий протокол пакета.

Цена ошибки: секрет уезжает на второй сервер частью настроек; умолчание выдаётся за записанное — гость получает
значения, которых администратор не ставил, и смена умолчания в следующем выпуске до него не доходит; незнакомый
ключ, который лежит в файле, теряется по дороге; сломанный файл молча пропадает из пакета, и гость поднимается без
этих настроек, не зная почему; перечень сломанных отстаёт от правки руками; чтение что-то пишет в файлы.
"""
from __future__ import annotations

from awgbot.agent.reserve.package import ports as package_ports
from awgbot.agent.settings import api as settings_api
from awgbot.agent.settings import model as settings_model
from awgbot.agent.settings.model import Limits, Setting
from awgbot.proto.ops import same_signature

from . import _make

MON = settings_model.MONITOR_MINUTES
HEALTH = "agent/health.yaml"
# секрет, объявленный в обычном файле раскладки: так он не лежит, но выгрузка обязана отсеять его и тогда
PIN = Setting("app.health.pin", "", Limits("str"), HEALTH, secret=True)


def _snapshot(st: _make.SettingsStand) -> dict[str, str]:
    return {str(p.relative_to(st.root)): p.read_text(encoding="utf-8") for p in st.root.rglob("*") if p.is_file()}


def test_the_operations_have_the_names_and_signatures_of_the_package_protocol():
    for name in ("files", "broken"):
        got = getattr(settings_api.Api, name, None)
        assert got is not None, f"у settings нет операции {name} — пакет не соберётся без переходника"
        same_signature(f"settings.{name}", getattr(package_ports.ConfFiles, name), got)


def test_files_give_the_values_as_they_lie_without_defaults(tmp_path):
    st = _make.stand(tmp_path, values={_make.STEP: 90, _make.MODE: "slow"})
    got = st.api.files()
    assert got[HEALTH] == {_make.STEP.key: 90, _make.MODE.key: "slow"}, \
        "выгрузка дописала умолчания или потеряла записанное"


def test_files_keep_keys_without_a_declaration(tmp_path):
    """Ключ, которого нет в объявлениях, едет как лежит: так ехал файл настроек и прежде."""
    st = _make.stand(tmp_path, values={_make.STEP: 90}, extra={HEALTH: {"health.legacy": 7}})
    assert st.api.files()[HEALTH].get("app.health.legacy") == 7, "незнакомый ключ файла потерян выгрузкой"


def test_files_carry_no_secret(tmp_path):
    decls = _make.declared() + (PIN,)
    st = _make.stand(tmp_path, values={_make.STEP: 90}, extra={HEALTH: {"health.pin": "DUMMY"}}, decls=decls)
    got = st.api.files()
    flat = {k for keys in got.values() for k in keys}
    assert PIN.key not in flat and _make.TOKEN.key not in flat, "секрет попал в выгрузку настроек"
    assert all(v != "DUMMY" for keys in got.values() for v in keys.values())
    assert "agent/secrets.env" not in got, "файл секретов попал в выгрузку настроек"


def test_a_broken_file_is_named_and_left_out(tmp_path):
    st = _make.stand(tmp_path, values={MON: 5, _make.STEP: 90})
    (st.root / HEALTH).write_text("app: [\n", encoding="utf-8")
    got = st.api.files()
    broken = st.api.broken()
    assert HEALTH not in got, "файл, который не разобрался, выгружен как пустой или частичный"
    assert HEALTH in broken and broken[HEALTH], "сломанный файл не назван или назван без причины"
    assert any(MON.key in keys for keys in got.values()), "сломанный файл унёс с собой исправные"


def test_broken_reads_the_files_now(tmp_path):
    """Перечень сломанных — по чтению сейчас: файл починили руками — без чтения `files` он уже не в перечне."""
    st = _make.stand(tmp_path, values={_make.STEP: 90})
    (st.root / HEALTH).write_text("app: [\n", encoding="utf-8")
    assert HEALTH in st.api.broken()
    _make.write(st.root, {_make.STEP: 90})
    assert HEALTH not in st.api.broken(), "перечень сломанных отстал от правки файла"


def test_the_reads_write_nothing(tmp_path):
    st = _make.stand(tmp_path, values={MON: 5, _make.STEP: 90})
    before = _snapshot(st)
    st.api.files()
    st.api.broken()
    assert _snapshot(st) == before
    assert st.changed == [] and st.events.signals() == []


def test_only_the_server_serves_the_package_reads():
    assert {"files", "broken"} <= settings_api.SERVED["server"]
    assert not {"files", "broken"} & (settings_api.SERVED["gateway"] | settings_api.SERVED["guest"])
