"""Чтения `gw.reserve` без пары и с парой: `link`, `vote`, `tgvia`, `prints`, `snapshot`, `observe`; поверхность
договора (операции, такты, задачи, настройки).

Цена ошибки: шлюз без пары, показывающий «резерв недоступен», будит администратора зря; чтение, которое ходит к
службе хоста, вешает панель бота шлюза на сроке скрипта; снимок, собранный не из локального, тормозит такт монитора.
"""
from __future__ import annotations

from awgbot.agent.gw.reserve import api as rsv_api, model as m
from awgbot.agent.quorum.model import SETTINGS as QUORUM_SETTINGS
from awgbot.agent.wire.gwchan import prints
from awgbot.agent.wire.gwchan.snapshot import RSV_SEEN

from . import _make as M


def test_the_contract_serves_eight_operations_on_the_gateway_only():
    assert rsv_api.SERVED == {"gateway": frozenset({"link", "vote", "tgvia", "prints", "snapshot", "section_put",
                                                    "quorum_put", "observe"})}


def test_three_settings_and_no_quorum_digits_of_its_own():
    """Цифры голосующего — раздел документа, без него — постоянные `Timing()`: ключа настройки цифр кворума у шлюза
    нет (правка такого ключа на шлюзе разошлась бы с лидером)."""
    assert {s.key for s in m.SETTINGS} == {"app.gateway.reserve_suspect_seconds", "app.gateway.reserve_probe_seconds",
                                           "app.gateway.guest_channel_port"}
    assert (m.SUSPECT_S.default, m.PROBE_S.default, m.GUEST_PORT.default) == (40, 15, 8787)
    assert not {s.key for s in m.SETTINGS} & {s.key for s in QUORUM_SETTINGS}


def test_the_module_declares_its_ticks_and_long_tasks(rig):
    jobs = {j.name: j for j in rig.st.built.jobs}
    assert {"gw.reserve.tick", "gw.reserve.quorum"} <= set(jobs)
    assert {t.name for t in rig.st.built.tasks} >= {"gw.reserve.guest", "gw.reserve.probes"}
    assert jobs["gw.reserve.tick"].network and jobs["gw.reserve.tick"].jitter > 0, \
        "такт резерва ходит в DNS — со сдвигом (строго периодический запрос — маячок)"


def test_without_the_pair_every_read_says_none(rig):
    assert rig.api.link() is None
    assert rig.api.vote() is None
    assert rig.api.tgvia() is None
    assert rig.api.prints() == ("", ""), "раздела нет — пустой отпечаток (заглушка)"
    assert rig.api.snapshot() == (None, None)


def test_without_the_pair_the_reserve_link_is_no_alarm(rig):
    bad = [c for c in rig.api.observe() if c.code == "rsv_link" and c.ok is False]
    assert bad == [], "пары нет — резервный линк не неисправен"


INSTANT_GW_HOST = {"link", "uplink", "plumbing"}       # чтения gw.host по последнему такту — мгновенные


def test_the_reads_do_not_touch_the_host(rig):
    """Чтения мгновенные: ни службы хоста, ни операций соседа со сроком скрипта (мгновенные чтения соседа — можно)."""
    rig.put()
    rig.qput()
    rig.tick()
    host, gw = len(rig.host.calls), len(rig.gw.calls)
    rig.api.link(), rig.api.vote(), rig.api.tgvia(), rig.api.prints(), rig.api.snapshot()
    assert len(rig.host.calls) == host, f"чтение позвало службу хоста: {rig.host.ops()[host:]}"
    slow = [op for op in rig.gw.ops()[gw:] if op not in INSTANT_GW_HOST]
    assert slow == [], f"чтение позвало операцию gw.host со сроком скрипта: {slow}"


def test_the_link_read_names_both_servers_and_the_counters(rig):
    rig.put()
    rig.tick()
    link = rig.api.link()
    assert (link.name, link.peer_name) == (M.NAME, M.PEER)
    assert link.open is False and link.open_since is None and link.pending is False
    assert link.seen == "ok" and link.rx > 0, "линк поднят и принимает — на связи, счётчики из такта"


def test_the_prints_are_the_wire_prints_of_the_standing_sections(rig):
    sec, q = M.section(), M.qsection()
    rig.put(sec)
    rig.qput(q)
    assert rig.api.prints() == (prints.reserve_print(sec), prints.quorum_print(q))


def test_a_new_peer_name_changes_the_print_as_the_server_counts_it(rig):
    """Отпечаток раздела несёт имя второго сервера: иначе сервер слал бы документ с новым именем по кругу. Смена
    одного имени — не «сменилось» (уведомления «применено» о переименовании нет)."""
    rig.put()
    before = rig.api.prints()[0]
    new = M.section(peer_name="Gamma")
    assert rig.put(new).changed is False
    assert rig.api.prints()[0] == prints.reserve_print(new) != before
    assert rig.api.link().peer_name == "Gamma"


def test_the_snapshot_is_built_from_local_state(rig):
    rig.put()
    rig.qput()
    rig.tick()
    calls = len(rig.host.calls)
    rsv, quo = rig.api.snapshot()
    assert len(rig.host.calls) == calls, "снимок — только из локального"
    assert rsv is not None and rsv.seen in RSV_SEEN and rsv.open is False
    assert quo is not None and (quo.g, quo.e, quo.q) == (M.G, M.E, 2)


def test_observe_reports_the_reserve_link_in_its_own_soft_group(rig):
    """Молчащий резерв — не авария обвязки: проверка в группе `rsv`."""
    rig.put()
    rig.tick()
    checks = [c for c in rig.api.observe() if c.code == "rsv_link"]
    assert len(checks) == 1 and checks[0].group == "rsv" and checks[0].ok is True
    assert checks[0].note.names == (M.PEER,), "проверка резервного линка называет резерв, а не свой сервер"


def test_observe_says_the_reserve_link_is_down_after_the_silence(rig):
    rig.put()
    rig.tick()
    rig.scene.alive = False
    for _ in range(20):
        rig.tick(5)
    assert rig.api.link().seen == "down"
    checks = [c for c in rig.api.observe() if c.code == "rsv_link"]
    assert checks and checks[0].ok is False and checks[0].group == "rsv"


def test_the_tgvia_read_without_the_bypass_is_off(rig):
    rig.put()
    rig.tick()
    via = rig.api.tgvia()
    assert via is not None and via.on is False and via.since is None
