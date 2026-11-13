"""Роль gateway: пробы, гистерезис, панель (docs/ROADMAP.md, п.7, этап 1)."""
from __future__ import annotations

from awgbot.domain import gwchecks as gc

import subprocess

import pytest

import awgbot.common.config as config
from awgbot.domain import gateway as gw
from awgbot.domain.gateway import GatewayServices, GwStatus, GwCheck
from awgbot.infra.db import Database
from awgbot.proto import events as ev
from awgbot.proto import events_load
from tests import eventkit


@pytest.fixture()
def db(tmp_path):
    d = Database(tmp_path / "gw.db")
    d.init_schema()
    return d


@pytest.fixture()
def svc(db):
    return GatewayServices(db)


def _cp(rc=0, out=""):
    return subprocess.CompletedProcess([], rc, stdout=out.encode(), stderr=b"")


# ── роль в validate ──────────────────────────────────────────────────────────

def test_gateway_role_does_not_require_server_topology(monkeypatch):
    """Шлюз не выдаёт конфигов — требовать server_host/port у агента значило бы
    заставлять установщика выдумывать значения, которые никто не прочтёт."""
    monkeypatch.setattr(config, "BOT_TOKEN", "t")
    monkeypatch.setattr(config, "ADMIN_ID", 1)
    monkeypatch.setattr(config, "SERVER_HOST", "")
    monkeypatch.setattr(config, "SERVER_PORT", None)
    monkeypatch.setattr(config, "ROLE", "gateway")
    config.validate()                                    # не поднимает

    monkeypatch.setattr(config, "ROLE", "client")
    with pytest.raises(RuntimeError):
        config.validate()


def test_unknown_role_fails_loudly(monkeypatch):
    monkeypatch.setattr(config, "BOT_TOKEN", "t")
    monkeypatch.setattr(config, "ADMIN_ID", 1)
    monkeypatch.setattr(config, "ROLE", "gatewy")
    with pytest.raises(RuntimeError):
        config.validate()


# ── покрытие ядер ────────────────────────────────────────────────────────────

def test_kernel_coverage_reports_kernels_without_module(svc, tmp_path):
    """Дыра, найденная руками: dkms молча пропускает ядро без headers, и ребут
    в него оставляет шлюз без awg. Агент обязан видеть это заранее — но только
    для ядер, в которые машина реально загрузится: тот же вариант платы и не
    старее запущенного. Чужие платы (-2712 на Pi 4) и старые ядра — не шум."""
    for k, with_mod in (("6.18.39+rpt-rpi-v8", True),      # запущенное
                        ("6.18.44+rpt-rpi-v8", False),     # новое из apt — ДЫРА
                        ("6.18.34+rpt-rpi-v8", False),     # старое — назад не идём
                        ("6.18.44+rpt-rpi-2712", False),   # другая плата — никогда
                        ("6.18.39+rpt-rpi-v7l", False)):
        d = tmp_path / k / "updates" / "dkms"
        d.mkdir(parents=True)
        if with_mod:
            (d / "amneziawg.ko.xz").write_bytes(b"x")
    missing, total = svc.kernel_coverage(modules_root=str(tmp_path),
                                         running="6.18.39+rpt-rpi-v8")
    assert total == 2
    assert missing == ["6.18.44+rpt-rpi-v8"]


def test_kernel_coverage_running_without_module_is_reported(svc, tmp_path):
    (tmp_path / "6.18.39+rpt-rpi-v8").mkdir()
    missing, total = svc.kernel_coverage(modules_root=str(tmp_path),
                                         running="6.18.39+rpt-rpi-v8")
    assert (missing, total) == (["6.18.39+rpt-rpi-v8"], 1)


# ── гистерезис ───────────────────────────────────────────────────────────────

def test_streak_alert_arms_after_n_and_disarms_after_n(svc):
    """Алерт после N плохих ПОДРЯД, отбой после N хороших; None не двигает
    счётчики — «не смог посмотреть» не равно ни норме, ни отказу."""
    fire = lambda bad: svc._streak_alert("t", bad, 3, "ПЛОХО", "ОК")
    assert fire(True) == [] and fire(True) == []
    assert fire(None) == [], "None сдвинул счётчик"
    notes = fire(True)
    assert len(notes) == 1 and notes[0].text == "ПЛОХО"
    assert notes[0].force_sound is True, "алерт шлюза обязан быть громким"
    notes[0].on_sent()                      # рассылка доложила о доставке
    assert fire(True) == [], "повторный алерт при уже взведённом"
    assert fire(False) == [] and fire(False) == []
    notes = fire(False)
    assert len(notes) == 1 and notes[0].text == "ОК"
    notes[0].on_sent()
    assert fire(False) == []


def test_undelivered_alert_leaves_no_lone_recovery(svc):
    """Связь у шлюза падает вместе с линком, и алерт не улетает. Отметку
    «показан» ставили до отправки — админ получал только «✅ Линк ожил», и
    беда выглядела так, будто её не было. Не дошло — повторяем; починилось
    раньше, чем вернулась связь, — отбой не о чем."""
    fire = lambda bad: svc._streak_alert("t3", bad, 2, "ПЛОХО", "ОК")
    fire(True)
    assert [n.text for n in fire(True)] == ["ПЛОХО"]
    assert [n.text for n in fire(True)] == ["ПЛОХО"], "недоставленный алерт не повторён"
    assert fire(False) == [] and fire(False) == [], "отбой без алерта"


def test_delivered_recovery_is_repeated_until_it_lands(svc):
    fire = lambda bad: svc._streak_alert("t4", bad, 1, "ПЛОХО", "ОК")
    fire(True)[0].on_sent()
    assert [n.text for n in fire(False)] == ["ОК"]      # доставку не подтвердили
    assert [n.text for n in fire(False)] == ["ОК"]
    fire(False)[0].on_sent()
    assert fire(False) == []


def test_one_good_measurement_resets_the_bad_streak(svc):
    fire = lambda bad: svc._streak_alert("t2", bad, 3, "ПЛОХО", "ОК")
    fire(True); fire(True); fire(False)
    assert fire(True) == [] and fire(True) == [], "серия не сбросилась"


# ── пробы ────────────────────────────────────────────────────────────────────

def test_versions_parses_modinfo(svc, core_inproc):
    """Версию и srcversion модуля читает служба хоста (`modinfo amneziawg`, срок прежний)."""
    core_inproc.facts.module = ("3.1.20260812", "ABCDEF")
    assert svc.versions() == ("3.1.20260812", "ABCDEF")
    run = [e for e in core_inproc.host.events if e.kind == "run"][-1]
    assert (run.argv, run.timeout) == (("modinfo", "amneziawg"), 10.0)
    core_inproc.facts.module = None
    assert svc.versions() == ("", ""), "модуля на диске нет — пустые строки, как прежде"


@pytest.mark.parametrize("answer", ["failed", "timeout", "unavailable", "output"])
def test_versions_not_read_are_empty_and_never_cached(svc, monkeypatch, core_inproc, answer):
    """Служба хоста не ответила про модуль — «не узнать»: панель рисует пустые
    строки, как прежде при отказе modinfo, но в кэш статики (45 минут) такой
    ответ не идёт — следующий тик спрашивает снова."""
    from awgbot.core.os.host import Done
    from awgbot.infra import hostmetrics
    from awgbot.proto.errors import ApiError
    monkeypatch.setattr(svc, "kernel_coverage", lambda: ([], 1))
    monkeypatch.setattr(hostmetrics, "read_smart_health", lambda: None)
    core_inproc.host.on(("modinfo", "amneziawg"), {
        "failed": ApiError("failed", {"cmd": "modinfo", "why": "spawn", "os": "EACCES"}),
        "timeout": ApiError("failed", {"cmd": "modinfo", "why": "timeout", "tail": ""}),
        "unavailable": ApiError("unavailable", {"cmd": "modinfo"}),
        "output": Done(0, "что-то не про модуль\n", "")}[answer])
    assert svc.versions() == ("", "")
    assert svc._static()[0] == ("", "") and "_static_cache" not in svc.__dict__, "неузнанное легло в кэш"
    core_inproc.facts.wire(core_inproc.host)
    core_inproc.facts.module = ("3.1.20260812", "ABCDEF")
    assert svc._static()[0] == ("3.1.20260812", "ABCDEF"), "после отказа спросили снова"
    asked = core_inproc.calls.count("host.awg_module")
    assert svc._static()[0] == ("3.1.20260812", "ABCDEF") and core_inproc.calls.count("host.awg_module") == asked, \
        "узнанное — из кэша"


def test_smart_not_read_is_never_cached(svc, monkeypatch, core_inproc):
    """То же про SMART: отказ службы хоста — не «SMART спрашивать не о чем»."""
    from awgbot.infra import hostmetrics
    from awgbot.proto.errors import ApiError
    monkeypatch.setattr(svc, "kernel_coverage", lambda: ([], 1))
    monkeypatch.setattr(hostmetrics, "root_block_device", lambda: "/dev/sda")
    core_inproc.facts.module = ("3.1.20260812", "ABCDEF")
    core_inproc.host.on(("smartctl", "-H"), ApiError("failed", {"cmd": "smartctl", "why": "timeout", "tail": ""}))
    assert svc._static()[2] is None and "_static_cache" not in svc.__dict__
    core_inproc.facts.wire(core_inproc.host)
    core_inproc.facts.smart = 8
    assert svc._static()[2] == "FAIL" and "_static_cache" in svc.__dict__
    core_inproc.facts.smart = None                       # smartctl на хосте нет: это ответ, а не отказ
    svc.invalidate_static()
    assert svc._static()[2] is None and "_static_cache" in svc.__dict__, "«нечем посмотреть» кэшируется"


def test_link_status_reads_freshest_handshake(svc, monkeypatch, core_inproc):
    """Хендшейк и счётчики линка — одним вопросом core (`iface.show`)."""
    import awgbot.util.timeutil as tu
    from tests.corekit import wgkey
    now = tu.now().timestamp()
    pub = wgkey("DUMMYPUB1")
    aw = core_inproc.awg().put(config.GW_LINK_IF, f"[Interface]\nPrivateKey = {wgkey('DUMMYPRIV')}\n\n"
                                                  f"[Peer]\nPublicKey = {pub}\nAllowedIPs = 10.9.1.0/24\n")
    aw.live[pub] = ("1.2.3.4:1", int(now - 40), 1000, 2000)
    up, age, rx, tx = svc.link_status()
    assert up and 35 <= age <= 60 and rx == 1000 and tx == 2000, (up, age, rx, tx)
    assert [c for c in core_inproc.host.commands() if c[:2] == ("awg", "show")] == [
        ("awg", "show", config.GW_LINK_IF, "dump")], "один вызов вместо двух"


_ALL_CHAINS = ("input", "tunnel_in", "forward", "postrouting", "output")


def _guard_json(sets: dict, chains=None, masq=("end0", "awg0")):
    chains = _ALL_CHAINS if chains is None else chains
    import json
    items = [{"metainfo": {}}]
    for name, elems in sets.items():
        items.append({"set": {"family": "inet", "name": name, "table": "awg_gw_guard",
                              "elem": list(elems)}})
    for c in chains:
        items.append({"chain": {"family": "inet", "table": "awg_gw_guard", "name": c}})
    for iface in masq:
        items.append({"rule": {"family": "inet", "table": "awg_gw_guard", "chain": "postrouting",
                               "expr": [{"match": {"op": "==", "left": {"meta": {"key": "oifname"}},
                                                   "right": iface}}, {"masquerade": None}]}})
    return json.dumps({"nftables": items})


GUARD_LIST = ("nft", "-j", "list", "table", "inet", "awg_gw_guard")
FWD_LIST = ("nft", "-j", "list", "chain", "ip", "filter", "FORWARD")
IPT_FWD = ("iptables", "-w", "2", "-S", "FORWARD")


def _guard_run(core, sets, chains=None, fwd_policy="accept", masq=("end0", "awg0"), iptables_s=""):
    """Таблицу awg_gw_guard и чужой FORWARD читает core: их ответы — у
    подставного хоста core (`sets=None` — таблицы нет, `iptables_s=None` —
    iptables нет). Возвращает subprocess-стаб для того, что прежний слой пока
    зовёт сам (systemctl, ip)."""
    import json
    from awgbot.core.os.host import Done
    from awgbot.proto.errors import ApiError
    core.host.on(GUARD_LIST, Done(1, "", "Error: No such file or directory") if sets is None
                 else Done(0, _guard_json(sets, chains, masq), ""))
    core.host.on(FWD_LIST, Done(0, json.dumps({"nftables": [{"chain": {"name": "FORWARD", "policy": fwd_policy}}]}), ""))
    core.host.on(IPT_FWD, ApiError("unavailable", {"cmd": "iptables"}) if iptables_s is None
                 else Done(0, iptables_s, ""))

    def run(argv, timeout=10, **kw):
        a = list(argv)
        assert a[:1] != ["nft"] and a[:1] != ["iptables"], f"агент сам зовёт {a[0]} — таблицы шлюза читает core"
        if a[:2] == ["systemctl", "is-enabled"]:
            return _cp(0)
        if a[:3] == ["ip", "route", "show"]:
            return _cp(0, "default via 1.2.3.4 dev eth0\n")
        return _cp(0)
    return run


def test_plumbing_reads_the_guard_table(svc, monkeypatch, core_inproc):
    """Обвязка — одна nft-таблица; проверки читают её одним `nft -j list table`."""
    import subprocess as sp
    monkeypatch.setattr(config, "GW_CLIENT_SUBNET", "10.9.1.0/24")
    run = _guard_run(core_inproc, {"tunnel_nets4": ["10.9.1.0/24", "10.99.99.0/30"],
                      "tg_nets4": list(GatewayServices.TG_RANGES)})
    monkeypatch.setattr(sp, "run", lambda argv, **kw: run(argv))
    monkeypatch.setattr(gw.base, "pathlib_read", lambda p: "1\n")
    checks = {c.name: c for c in svc.plumbing_checks()}
    assert checks[gc.CHECK_MASQ_ISOLATION].ok is True
    assert checks[gc.CHECK_CHAINS].ok is True
    assert checks[gc.CHECK_FORWARD_POLICY].ok is True
    assert checks[gc.CHECK_IP_FORWARD].ok is True
    assert gc.CHECK_GUARD not in checks
    assert svc.tg_mark_missing(svc._guard_info) == []
    assert core_inproc.host.commands().count(GUARD_LIST) == 1, core_inproc.host.commands()


def test_plumbing_flags_foreign_subnet_and_missing_table(svc, monkeypatch, core_inproc):
    import subprocess as sp
    monkeypatch.setattr(config, "GW_CLIENT_SUBNET", "10.9.1.0/24")
    run = _guard_run(core_inproc, {"tunnel_nets4": ["10.8.1.0/24"], "tg_nets4": []}, chains=("input",))
    monkeypatch.setattr(sp, "run", lambda argv, **kw: run(argv))
    monkeypatch.setattr(gw.base, "pathlib_read", lambda p: "1\n")
    checks = {c.name: c for c in svc.plumbing_checks()}
    assert checks[gc.CHECK_MASQ_ISOLATION].ok is False, "бандл под другую подсеть"
    assert checks[gc.CHECK_CHAINS].ok is False
    # таблицы нет вовсе
    run = _guard_run(core_inproc, None)
    monkeypatch.setattr(sp, "run", lambda argv, **kw: run(argv))
    checks = {c.name: c for c in svc.plumbing_checks()}
    assert checks[gc.CHECK_GUARD].ok is False
    assert svc.tg_mark_missing(None) == list(GatewayServices.TG_RANGES)


def test_masquerade_check_disabled_without_subnet_is_unknown_not_ok(svc, monkeypatch, core_inproc):
    """Без gateway.client_subnet проверка выключена — ⚪ «нечем проверить», а не ✅."""
    import subprocess as sp
    monkeypatch.setattr(config, "GW_CLIENT_SUBNET", "")
    run = _guard_run(core_inproc, {"tunnel_nets4": ["10.9.1.0/24"], "tg_nets4": []})
    monkeypatch.setattr(sp, "run", lambda argv, **kw: run(argv))
    monkeypatch.setattr(gw.base, "pathlib_read", lambda p: "1\n")
    checks = {c.name: c for c in svc.plumbing_checks()}
    assert checks[gc.CHECK_MASQ_ISOLATION].ok is None


def test_foreign_drop_policy_on_forward_is_reported(svc, monkeypatch, core_inproc):
    """accept в нашей таблице не отменяет drop в чужой: чужой DROP на
    FORWARD молча перекрыл бы транзит пользователей."""
    import subprocess as sp
    monkeypatch.setattr(config, "GW_CLIENT_SUBNET", "10.9.1.0/24")
    run = _guard_run(core_inproc, {"tunnel_nets4": ["10.9.1.0/24"], "tg_nets4": []}, fwd_policy="drop")
    monkeypatch.setattr(sp, "run", lambda argv, **kw: run(argv))
    monkeypatch.setattr(gw.base, "pathlib_read", lambda p: "1\n")
    checks = {c.name: c for c in svc.plumbing_checks()}
    assert checks[gc.CHECK_FORWARD_POLICY].ok is False


def test_github_route_is_a_plumbing_check(svc):
    """С GitHub агент обновляется, а в юрисдикции шлюза он без туннеля
    недоступен — той же меткой в аплинк, что и Telegram. Старая обвязка набора
    не знает: совет — новый файл конфигурации, реассерт не поможет."""
    from awgbot.domain.gateway import GatewayServices
    full = {"sets": {"gh_nets4": set(GatewayServices.GH_RANGES)}}
    assert svc.gh_route_check(full).ok is True
    part = {"sets": {"gh_nets4": {"140.82.112.0/20"}}}
    c = svc.gh_route_check(part)
    assert c.ok is False and "«🚑 Восстановить»" in c.detail
    assert svc.gh_route_check(None).ok is False, "таблицы нет — маршрута нет"


# ── тик монитора ─────────────────────────────────────────────────────────────

def _quiet_status(**kw):
    st = GwStatus(link_up=True, handshake_age=10.0,
                  checks=[GwCheck("MASQUERADE", True)], temp=50.0, disk=30.0,
                  throttled={"raw": 0, "now": [], "ever": []},
                  module_version="v", srcversion="s", kernels_total=3,
                  egress_ms=25.0, egress_ok=True, egress_src="проба")
    for k, v in kw.items():
        setattr(st, k, v)
    return st


def test_dead_link_alerts_after_two_ticks(svc, monkeypatch):
    monkeypatch.setattr(svc, "status", lambda: _quiet_status(handshake_age=9999.0))
    assert svc.monitor_tick() == [] and not eventkit.queued(svc, ev.evt_gateway_link_down)
    assert svc.monitor_tick() == []
    (alarm,) = eventkit.queued(svc, ev.evt_gateway_link_down)
    assert (alarm.variant, alarm.urgency) == ("loud", "critical")


def test_quiet_gateway_produces_no_notes_and_stores_snapshot(svc, monkeypatch):
    monkeypatch.setattr(svc, "status", lambda: _quiet_status())
    assert svc.monitor_tick() == []
    snap = svc.cached_status(60)
    assert snap is not None and snap.link_up is True and snap.handshake_age == 10.0
    assert snap.checks and snap.checks[0].name == "MASQUERADE", "проверки не пережили снимок"
    assert svc.cached_status(-1) is None, "устаревший снимок должен отвергаться"


# ── панель ───────────────────────────────────────────────────────────────────

def test_panel_renders_on_a_dead_gateway():
    """Панель обязана рисоваться и на полумёртвом шлюзе — именно тогда она
    нужнее всего."""
    from awgbot.bot import texts
    out = texts.gateway_panel(GwStatus(), chan={"online": False, "role": ""})
    # канал обязателен: строка о нём есть всегда, и без связи тоже
    assert out.splitlines()[:4] == ["🛰 <b>шлюз</b> 🔴 линк лежит", "",
                                    "📡 Линк до сервера AWG 🔴 интерфейс лежит", "🔧 Канал конфигурации 🔴 нет связи"], out
    # трафика нет — «📊 0» не выводится (нули не выводим)
    assert "📊" not in out, out


# ── этап 2: операции ─────────────────────────────────────────────────────────

def test_tg_mark_ensure_reasserts_the_table_once_per_interval(svc, monkeypatch):
    """Таблицу правит только скрипт: недостающие диапазоны → рестарт юнита,
    и не чаще раза в интервал — устаревший бандл не должен дёргать юнит каждый тик."""
    from awgbot.infra import gwguard
    calls = []
    monkeypatch.setattr(gwguard, "reassert", lambda: (calls.append(1), (True, ""))[1])
    # реассерт смотрит, не запущен ли юнит уже, — без настоящего systemctl
    monkeypatch.setattr(gwguard, "unit_state", lambda: {"ActiveState": "active"})
    svc._last_reassert = float("-inf")   # «давно»: monotonic после перезагрузки меньше интервала
    assert svc.tg_mark_ensure(["149.154.160.0/20"]) == 1
    assert svc.tg_mark_ensure(["149.154.160.0/20"]) == 0, "второй раз подряд — ждём интервал"
    assert calls == [1]
    assert svc.tg_mark_ensure([]) == 0, "нечего чинить — юнит не трогаем"


# ── этап 3: самообновление — тот же механизм, что у основного бота ───────────

def test_gateway_confirms_applied_update_like_the_client_role(svc, monkeypatch):
    """Механизм общий (SelfUpdateMixin): после рестарта агент сверяет
    установленную версию с ожидаемой и отчитывается ровно один раз."""
    from awgbot.domain.releases import github as ghub
    monkeypatch.setattr(config, "INSTALLED_VERSION", "2.4.2")
    monkeypatch.setattr(ghub, "release_body", lambda tag: "заметки")
    svc.db.set_state("update_pending", "v2.4.2")
    note = svc.confirm_applied_update()
    assert note is not None and "2.4.2" in note.text
    assert note.keyboard == "update_done", "нет кнопки «В меню»"
    assert svc.confirm_applied_update() is None, "отчитался дважды"


def test_gateway_reports_update_that_did_not_apply(svc, monkeypatch):
    monkeypatch.setattr(config, "INSTALLED_VERSION", "2.4.1")
    svc.db.set_state("update_pending", "v2.4.2")
    note = svc.confirm_applied_update()
    assert note is not None and "2.4.1" in note.text and "2.4.2" in note.text


def test_tick_heals_uplink_policy_and_reports_once(svc, monkeypatch):
    """Пропавшее правило/маршрут аплинка перевыставляется в том же тике и
    об этом приходит одно уведомление — это событие, а не стрик."""
    monkeypatch.setattr(svc, "status", lambda: _quiet_status())
    fixes = iter([["правило по метке", "маршрут в аплинк"], []])
    monkeypatch.setattr(svc, "uplink_policy_heal", lambda: next(fixes))
    assert svc.monitor_tick() == []
    (got,) = eventkit.take(svc)
    assert got.name == ev.evt_gateway_tg_route_healed and got.urgency == "normal"
    assert got.fields == {"rules": ["правило по метке", "маршрут в аплинк"]}
    assert svc.monitor_tick() == [] and eventkit.said(svc) == []


def test_plumbing_reports_uplink_policy(svc, monkeypatch, core_inproc):
    import subprocess as sp
    from awgbot.infra import gwguard
    monkeypatch.setattr(config, "GW_CLIENT_SUBNET", "10.9.1.0/24")
    run = _guard_run(core_inproc, {"tunnel_nets4": ["10.9.1.0/24"], "tg_nets4": []})
    monkeypatch.setattr(sp, "run", lambda argv, **kw: run(argv))
    monkeypatch.setattr(gw.base, "pathlib_read", lambda p: "1\n")
    monkeypatch.setattr(gwguard, "uplink_interface", lambda: "awg0")
    monkeypatch.setattr(gwguard, "uplink_policy", lambda i: {"rule": True, "route": False})
    checks = {c.name: c for c in svc.plumbing_checks()}
    assert checks["политика аплинка"].ok is False and "маршрут в awg0" in checks["политика аплинка"].detail
    monkeypatch.setattr(gwguard, "uplink_policy", lambda i: {"rule": True, "route": True})
    checks = {c.name: c for c in svc.plumbing_checks()}
    assert checks["политика аплинка"].ok is True
    assert checks["маскарад в аплинк"].ok is True, "masquerade в awg0 стоит"
    # без маскарада в аплинк агент на чистой машине нем — проверка это видит
    run = _guard_run(core_inproc, {"tunnel_nets4": ["10.9.1.0/24"], "tg_nets4": []}, masq=("end0",))
    monkeypatch.setattr(sp, "run", lambda argv, **kw: run(argv))
    checks = {c.name: c for c in svc.plumbing_checks()}
    assert checks["маскарад в аплинк"].ok is False and "«🚑 Восстановить»" in checks["маскарад в аплинк"].detail
    monkeypatch.setattr(gwguard, "uplink_interface", lambda: "")
    assert {c.name: c for c in svc.plumbing_checks()}["политика аплинка"].ok is None


# ── экономия тика: аплинк и политика снимаются один раз, юнит — в статике ────

def test_tick_reuses_uplink_probe_for_heal(svc, monkeypatch, core_inproc):
    """Автодетект аплинка шёл в тике дважды: в проверках и в
    самовосстановлении. Heal берёт аплинк, который только что сняли проверки;
    недостающее core ставит сам по ядру (`route.gw_policy_put`); вне тика —
    аплинк снимается заново."""
    import subprocess as sp
    from awgbot.infra import gwguard
    monkeypatch.setattr(config, "GW_CLIENT_SUBNET", "10.9.1.0/24")
    run = _guard_run(core_inproc, {"tunnel_nets4": ["10.9.1.0/24"], "tg_nets4": []})
    monkeypatch.setattr(sp, "run", lambda argv, **kw: run(argv))
    monkeypatch.setattr(gw.base, "pathlib_read", lambda p: "1\n")
    calls = {"iface": 0, "policy": 0, "ensure": []}

    def iface():
        calls["iface"] += 1; return "awg0"

    def policy(i):
        calls["policy"] += 1; return {"rule": False, "route": True}

    def ensure(i):
        calls["ensure"].append(i); return ["правило по метке"]
    monkeypatch.setattr(gwguard, "uplink_interface", iface)
    monkeypatch.setattr(gwguard, "uplink_policy", policy)
    monkeypatch.setattr(gwguard, "uplink_policy_ensure", ensure)

    svc.plumbing_checks()
    assert svc.uplink_policy_heal() == ["правило по метке"]
    assert calls["iface"] == 1 and calls["policy"] == 1, "heal снял аплинк/политику заново"
    assert calls["ensure"] == ["awg0"]
    svc.uplink_policy_heal()                     # вне тика — свои пробы
    assert calls["iface"] == 2 and calls["ensure"] == ["awg0", "awg0"]


def test_heal_puts_the_missing_rule_at_core_in_the_generator_form(svc, monkeypatch, core_inproc):
    """Сквозь core: правила по метке нет — heal ставит его без маски (как
    генератор), маршрут таблицы аплинка не трогает, правил не снимает."""
    from awgbot.infra import gwguard
    core_inproc.route.links.add("awg0")
    core_inproc.route.ip_routes[gwguard.UPLINK_TABLE] = [{"dst": "default", "dev": "awg0", "flags": []}]
    monkeypatch.setattr(gwguard, "uplink_interface", lambda: "awg0")
    assert svc.uplink_policy_heal() == ["правило по метке"]
    assert core_inproc.route.rule_lines() == [("1", "100")], core_inproc.route.rule_lines()
    assert not [c for c in core_inproc.host.commands() if c[:3] in (("ip", "rule", "del"), ("ip", "route", "replace"))]
    assert svc.uplink_policy_heal() == [], "повтор ничего не ставит"


def test_unit_enabled_is_cached_until_invalidated(svc, monkeypatch, core_inproc):
    """Включённость юнита (`unit.state` у core) — не на каждый тик: она
    меняется только руками; кнопки «Статус»/«Монитор здоровья» сбрасывают кэш."""
    import subprocess as sp
    from awgbot.core.os.host import Done
    from awgbot.infra import gwguard
    monkeypatch.setattr(config, "GW_CLIENT_SUBNET", "10.9.1.0/24")
    base = _guard_run(core_inproc, {"tunnel_nets4": ["10.9.1.0/24"], "tg_nets4": []})
    seen = []
    state = {"file": "enabled"}

    def show(argv, stdin):
        seen.append(1)
        return Done(0, f"ActiveState=active\nUnitFileState={state['file']}\nResult=success\n", "")
    core_inproc.host.on(("systemctl", "show", config.GW_UNIT), show)
    monkeypatch.setattr(sp, "run", lambda argv, **kw: base(argv))
    monkeypatch.setattr(gw.base, "pathlib_read", lambda p: "1\n")
    monkeypatch.setattr(gwguard, "uplink_interface", lambda: "")
    checks = {c.name: c for c in svc.plumbing_checks()}
    assert checks[gc.CHECK_UNIT].ok is True, checks[gc.CHECK_UNIT]
    svc.plumbing_checks()
    assert len(seen) == 1, "юнит спрашивали на каждый вызов"
    state["file"] = "disabled"
    svc.invalidate_static()
    checks = {c.name: c for c in svc.plumbing_checks()}
    assert len(seen) == 2
    assert checks[gc.CHECK_UNIT].ok is False and "не включён" in checks[gc.CHECK_UNIT].detail, checks[gc.CHECK_UNIT]
    # «включён» — как код 0 у `systemctl is-enabled`: не только enabled, но и static, indirect и прочие
    for file_state, ok in (("static", True), ("indirect", True), ("enabled-runtime", True), ("generated", True),
                           ("masked", False), ("not-found", False), ("", False)):
        state["file"] = file_state
        svc.invalidate_static()
        got = {c.name: c for c in svc.plumbing_checks()}[gc.CHECK_UNIT].ok
        assert got is ok, f"UnitFileState={file_state!r}: ok={got}, ожидалось {ok}"


def test_monitor_tick_is_a_single_commit(svc, monkeypatch):
    """Снимок панели, месячный трафик и стрики — один коммит за тик, а не три
    fsync на флеш шлюза."""
    monkeypatch.setattr(svc, "status", lambda: _quiet_status(rx=100, tx=50))
    monkeypatch.setattr(svc, "uplink_policy_heal", lambda: [])
    monkeypatch.setattr(svc, "tg_mark_ensure", lambda missing=None: 0)
    before = svc.db.commits
    svc.monitor_tick()
    assert svc.db.commits - before == 1, "тик стоил больше одной транзакции"
    assert svc.cached_status(60) is not None and svc.cached_status(60).month_rx == 100


def test_egress_probe_targets_in_parallel(svc, monkeypatch):
    """Две цели — разом: первый ответ и есть результат, медленную не ждём;
    все молчат — None."""
    import threading
    gate = threading.Event()                       # «медленная» цель висит, пока тест не отпустит

    class _Conn:
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def connect(addr, timeout=3.0):
        host, _ = addr
        if host == "slow":
            gate.wait(5); raise OSError("timeout")
        return _Conn()
    monkeypatch.setattr(gw.egress.socket, "create_connection", connect)
    monkeypatch.setattr(gw.egress.settings, "get", lambda k, d=None: ["slow", "fast"] if k.endswith("egress_targets") else d)
    try:
        assert svc.egress_probe() is not None
        assert not gate.is_set(), "ждали медленную цель"
    finally:
        gate.set()

    def all_dead(addr, timeout=3.0):
        raise OSError("down")
    monkeypatch.setattr(gw.egress.socket, "create_connection", all_dead)
    assert svc.egress_probe() is None


def test_egress_alert_has_its_own_short_streak(svc, monkeypatch):
    """Лежащий канал локальной сети равносилен лежащему линку — алерт на втором тике,
    а не на пятом."""
    monkeypatch.setattr(svc, "uplink_policy_heal", lambda: [])
    monkeypatch.setattr(svc, "tg_mark_ensure", lambda missing=None: 0)
    # «Канал лежит» — это вердикт egress_ok, а не отсутствие миллисекунд:
    # при вердикте по обратному трафику мс может не быть вовсе.
    monkeypatch.setattr(svc, "status",
                        lambda: _quiet_status(egress_ok=False, egress_ms=None, egress_src="проба"))
    svc.monitor_tick()
    assert not eventkit.queued(svc, ev.evt_gateway_uplink_down)
    svc.monitor_tick()
    assert eventkit.queued(svc, ev.evt_gateway_uplink_down)


def test_peer_nets_check_exists_only_when_the_bundle_brought_subnets(svc, monkeypatch):
    """Набор peer_nets4 против PEER_LAN_NETS из юнита; переменная пустая —
    функции на шлюзе нет, и проверки нет."""
    from awgbot.infra import gwguard
    monkeypatch.setattr(gwguard, "unit_env", lambda k: "")
    assert svc.peer_nets_check({"sets": {}}) is None
    monkeypatch.setattr(gwguard, "unit_env", lambda k: "192.168.1.0/24 192.168.2.0/24" if k == "PEER_LAN_NETS" else "")
    c = svc.peer_nets_check({"sets": {"peer_nets4": {"192.168.1.0/24"}}})
    assert c.ok is False and "192.168.2.0/24" in c.detail and "«🚑 Восстановить»" in c.detail
    assert svc.peer_nets_check({"sets": {"peer_nets4": {"192.168.1.0/24", "192.168.2.0/24"}}}).ok is True
    assert svc.peer_nets_check(None).ok is False


def test_lan_checks_alert_separately_and_quietly(svc, monkeypatch):
    """Тишина в пустой локальной сети или упавший резолвер — не «обвязка неисправна»
    с критичным звуком: у локальной сети свой стрик, не критичный."""
    from awgbot.domain.gateway import GwCheck
    lan = [GwCheck("трафик с роутера", False, "пакетов нет", group="lan")]
    monkeypatch.setattr(svc, "status", lambda: _quiet_status(checks=[GwCheck("MASQUERADE", True)] + lan))
    monkeypatch.setattr(svc, "uplink_policy_heal", lambda: [])
    for _ in range(5):
        assert svc.monitor_tick() == []
    assert eventkit.said_names(svc) == [ev.evt_gateway_transit_broken]
    (got,) = eventkit.queued(svc)
    assert events_load.catalog()[got.kind].resolved().mail_now is False, "тревога локальной сети — с письмом сразу"
    assert got.fields == {"checks": ["трафик с роутера — пакетов нет"]}, "в тревоге нет имени проверки"


# ── политика FORWARD: наши ACCEPT поверх чужого DROP ─────────────────────────

def _forward(svc, monkeypatch, core, iptables_s: str, policy: str = "drop"):
    """Проверки обвязки при чужом FORWARD с политикой policy и выводом
    `iptables -S FORWARD` iptables_s (None — iptables нет)."""
    import subprocess as sp
    monkeypatch.setattr(config, "GW_CLIENT_SUBNET", "10.9.1.0/24")
    monkeypatch.setattr(config, "GW_LINK_IF", "awglink")
    run = _guard_run(core, {"tunnel_nets4": ["10.9.1.0/24"], "tg_nets4": []}, fwd_policy=policy,
                     iptables_s=iptables_s)
    monkeypatch.setattr(sp, "run", lambda argv, **kw: run(argv))
    monkeypatch.setattr(gw.base, "pathlib_read", lambda p: "1\n")
    return {c.name: c for c in svc.plumbing_checks()}[gc.CHECK_FORWARD_POLICY]


def test_foreign_drop_with_our_link_accepts_is_not_a_false_alarm(svc, monkeypatch, core_inproc):
    """Чужой файервол поставил DROP, раздел 3a скрипта открыл транзит линку в
    той же цепочке. Транзит пользователей идёт — красная проверка здесь была бы
    ложной тревогой, из-за которой человек полез бы сносить чужой файервол."""
    c = _forward(svc, monkeypatch, core_inproc, "-P FORWARD DROP\n-A FORWARD -o awglink -j ACCEPT\n"
                                   "-A FORWARD -i awglink -j ACCEPT\n-A FORWARD -j ufw-user-forward\n")
    assert c.ok is True and c.detail == ""


@pytest.mark.parametrize("rules", [
    "-P FORWARD DROP\n-A FORWARD -j ufw-user-forward\n",                  # скрипт ещё не открыл
    "-P FORWARD DROP\n-A FORWARD -i awglink -j ACCEPT\n",                 # только в одну сторону
    "-P FORWARD DROP\n-A FORWARD -i awg0 -j ACCEPT\n-A FORWARD -o awg0 -j ACCEPT\n",   # не линку
    None,                                                                 # iptables не прочитался
])
def test_foreign_drop_without_our_link_accepts_stays_red(svc, monkeypatch, core_inproc, rules):
    """Без ACCEPT линка в обе стороны DROP чужой таблицы перекрывает транзит
    пользователей — проверка обязана оставаться красной и говорить, почему."""
    c = _forward(svc, monkeypatch, core_inproc, rules)
    assert c.ok is False, f"транзит перекрыт, а проверка зелёная при {rules!r}"
    assert "drop" in c.detail and "перекрывает транзит" in c.detail


def test_an_accept_policy_needs_no_iptables_at_all(svc, monkeypatch, core_inproc):
    c = _forward(svc, monkeypatch, core_inproc, None, policy="accept")
    assert c.ok is True


# ── реассерт не вмешивается в идущее применение ─────────────────────────────

def _reassert_host(svc, monkeypatch, state="active"):
    from awgbot.infra import gwguard
    calls: list[int] = []
    unit = {"ActiveState": state}
    monkeypatch.setattr(gwguard, "reassert", lambda: (calls.append(1), (True, ""))[1])
    monkeypatch.setattr(gwguard, "unit_state", lambda: dict(unit))
    svc._last_reassert = float("-inf")   # «давно»: monotonic после перезагрузки меньше интервала
    return calls, unit


def test_no_reassert_while_a_bundle_or_channel_settings_are_being_applied(svc, monkeypatch):
    """Включение режима без VPN минуты стоит на apt; таблицы awg_lan в это
    время ещё нет, и тик монитора, увидев это, перезапустил бы юнит обвязки —
    посреди dpkg. Пока идёт применение, реассерт молчит и интервал не тратит."""
    calls, _unit = _reassert_host(svc, monkeypatch)
    assert gw._APPLY_LOCK.acquire(blocking=False)
    try:
        assert svc._reassert_throttled("таблицы нет") is False
        assert svc.tg_mark_ensure(["149.154.160.0/20"]) == 0, "реассерт Telegram мимо замка"
    finally:
        gw._APPLY_LOCK.release()
    assert calls == [], "юнит перезапущен посреди применения"
    assert svc._reassert_throttled("таблицы нет") is True, (
        "после применения реассерт ждёт интервал, хотя не случился")
    assert calls == [1]


def test_no_reassert_while_the_unit_is_already_starting(svc, monkeypatch):
    """Юнит уже в activating — его запустил кто-то другой (бандл из чата,
    systemd после ребута). Второй рестарт убил бы тот, что идёт."""
    calls, unit = _reassert_host(svc, monkeypatch, state="activating")
    assert svc._reassert_throttled("таблицы нет") is False
    assert svc.tg_mark_ensure(["149.154.160.0/20"]) == 0
    assert calls == []
    unit["ActiveState"] = "active"
    assert svc.tg_mark_ensure(["149.154.160.0/20"]) == 1, "юнит поднялся — реассерт снова доступен"
    assert calls == [1]


def test_a_reassert_does_not_hold_the_apply_lock(svc, monkeypatch):
    """Замок берётся на время реассерта и отпускается — иначе следующий бандл
    из чата ждал бы его вечно."""
    calls, _unit = _reassert_host(svc, monkeypatch)
    assert svc._reassert_throttled("x") is True
    assert gw._APPLY_LOCK.acquire(blocking=False), "замок применения остался занят"
    gw._APPLY_LOCK.release()
    from awgbot.infra import gwguard
    svc._last_reassert = float("-inf")   # «давно»: monotonic после перезагрузки меньше интервала
    monkeypatch.setattr(gwguard, "reassert", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        svc._reassert_throttled("x")
    assert gw._APPLY_LOCK.acquire(blocking=False), "исключение в реассерте оставило замок занятым"
    gw._APPLY_LOCK.release()


# ── реассерт под общим замком: кнопка, SSH-пути, канал ───────────────────────

def test_reassert_guarded_refuses_while_applying_and_while_the_unit_starts(svc, monkeypatch):
    """Кнопка «Восстановить» и пути SSH раньше дёргали юнит мимо замка: параллельно
    с файлом конфигурации (apt под OMV) — dpkg interrupted. Теперь отказ словами."""
    calls, unit = _reassert_host(svc, monkeypatch)
    assert gw._APPLY_LOCK.acquire(blocking=False)
    try:
        ok, err = svc.reassert_guarded("тест")
    finally:
        gw._APPLY_LOCK.release()
    assert ok is False and err == svc.BUSY_APPLYING and calls == []
    unit["ActiveState"] = "activating"
    ok, err = svc.reassert_guarded("тест")
    assert ok is False and err == svc.BUSY_ACTIVATING and calls == []
    unit["ActiveState"] = "active"
    assert svc.reassert_guarded("тест") == (True, "") and calls == [1]
    assert svc.reassert() == (True, "") and calls == [1, 1], "кнопка ходит тем же путём"


def test_the_agent_of_the_gateway_starts_no_programs_itself():
    """Запуск программ с таймаутом у агента шлюза снят вместе с последним
    вызывающим (`modinfo`): всё, что требует программы, исполняет служба хоста."""
    import pathlib
    root = pathlib.Path(gw.__file__).parent
    assert not hasattr(gw.base, "_run") and not hasattr(gw, "_run")
    for path in sorted(root.rglob("*.py")):
        assert "subprocess" not in path.read_text(encoding="utf-8"), path


def test_masquerade_on_a_moved_default_route_is_flagged_and_reasserted(svc, monkeypatch, core_inproc):
    """OMV собрал bridge: маршрут по умолчанию ушёл на br0, masquerade пользователей
    стоит на end0 — РФ-доступ у всех молчит, а зонд с адреса устройства
    проходит. Проверка красная, тик перевыставляет обвязку."""
    import subprocess as sp
    from awgbot.infra import gwguard
    monkeypatch.setattr(config, "GW_CLIENT_SUBNET", "10.9.1.0/24")
    run = _guard_run(core_inproc, {"tunnel_nets4": ["10.9.1.0/24"], "tg_nets4": []})
    monkeypatch.setattr(sp, "run", lambda argv, **kw: run(argv))
    monkeypatch.setattr(gw.base, "pathlib_read", lambda p: "1\n")
    monkeypatch.setattr(gwguard, "uplink_interface", lambda: "awg0")
    monkeypatch.setattr(gwguard, "uplink_policy", lambda i: {"rule": True, "route": True})
    monkeypatch.setattr(gwguard, "default_route", lambda: {"present": True, "dev": "br0", "via": ""})   # masquerade у подставки: end0, awg0
    checks = {c.name: c for c in svc.plumbing_checks()}
    assert checks["маскарад пользователей"].ok is False and "br0" in checks["маскарад пользователей"].detail
    assert svc.__dict__.get("_masq_stale") is True
    monkeypatch.setattr(gwguard, "default_route", lambda: {"present": True, "dev": "end0", "via": ""})
    checks = {c.name: c for c in svc.plumbing_checks()}
    assert checks["маскарад пользователей"].ok is True and svc.__dict__.get("_masq_stale") is False
    # тик: красная проверка → реассерт (под замком и с интервалом)
    reasserts: list[str] = []
    monkeypatch.setattr(svc, "status", lambda: _quiet_status())
    monkeypatch.setattr(svc, "uplink_policy_heal", lambda: [])
    monkeypatch.setattr(svc, "tg_mark_ensure", lambda missing=None: 0)
    monkeypatch.setattr(svc, "_reassert_throttled", lambda why: reasserts.append(why) or True)
    svc.__dict__["_masq_stale"] = True
    svc.monitor_tick()
    assert reasserts and "маскарад" in reasserts[0]
    svc.monitor_tick()
    assert len(reasserts) == 1, "флаг не сброшен — реассерт на каждом тике"


def test_feeds_from_the_channel_are_fresh_while_the_session_lives(svc, monkeypatch):
    """Живая сессия — живой сервер (полуоткрытую после ребута ВПС добивает
    keepalive ядра): фиды из канала свежи, пока сессия жива, сколько бы сервер
    ни молчал — в здоровой сессии он молчит, роль шлёт только при смене. Канал
    оборван — запас 12 часов от последнего контакта."""
    import time as _t
    svc.db.set_state(svc._LAN_CHANNEL_HASH_KEY, "abc")
    svc.channel.online = True
    svc.channel.last_word = _t.time() - 13 * 3600
    assert svc.lan_feeds_from_channel_fresh() is True, "сервер молчит 13 часов в живой сессии — всё ещё свежо"
    svc.channel.online = False
    assert svc.lan_feeds_from_channel_fresh() is False, "канала нет и контакта не было"
    svc.db.set_state(svc._LAN_CHANNEL_AT_KEY, str(int(_t.time()) - 3600))
    assert svc.lan_feeds_from_channel_fresh() is True, "запас от последнего контакта не учтён"
    svc.db.set_state(svc._LAN_CHANNEL_AT_KEY, str(int(_t.time()) - 13 * 3600))
    assert svc.lan_feeds_from_channel_fresh() is False


def _fake_clock():
    """monotonic, который идёт на 10 с за вызов: ожидания «до N секунд» кончаются сразу."""
    t = [0.0]

    def now():
        t[0] += 10.0
        return t[0]
    return now


def test_module_label_is_the_built_tag_not_the_modinfo_version(svc, monkeypatch):
    """Монитор агента называет тег собранного модуля, как экран сервера на ВПС:
    строка version из modinfo у тегов 0827…0906 одна и та же и о собранном не
    говорит. Тега нет — остаётся строка modinfo."""
    from awgbot.infra import awglock
    monkeypatch.setattr(awglock, "built_module_tag", lambda: "v3.1.20260906")
    monkeypatch.setattr(awglock, "module_tag", lambda: "v3.1.20260812")
    assert svc.module_label("3.1.20260812") == "v3.1.20260906"
    monkeypatch.setattr(awglock, "built_module_tag", lambda: "")
    assert svc.module_label("3.1.20260812") == "v3.1.20260812", "собирали не мы — тег манифеста"
    monkeypatch.setattr(awglock, "module_tag", lambda: "")
    assert svc.module_label("3.1.20260812") == "3.1.20260812"


# ── «не узнать» — не красная проверка ────────────────────────────────────────
# Проверка без факта — ложная тревога в панели шлюза: человек идёт чинить то,
# что в порядке (сносить чужой файервол, включать включённый юнит).
@pytest.mark.parametrize("answer", [
    "timeout", "lock",
])
def test_an_unread_forward_chain_is_not_checked_rather_than_red(svc, monkeypatch, core_inproc, answer):
    import subprocess as sp
    from awgbot.core.os.host import Done
    from awgbot.proto.errors import ApiError
    monkeypatch.setattr(config, "GW_CLIENT_SUBNET", "10.9.1.0/24")
    monkeypatch.setattr(config, "GW_LINK_IF", "awglink")
    run = _guard_run(core_inproc, {"tunnel_nets4": ["10.9.1.0/24"], "tg_nets4": []}, fwd_policy="drop")
    core_inproc.host.on(IPT_FWD, ApiError("failed", {"cmd": "iptables", "why": "timeout", "tail": ""})
                        if answer == "timeout" else Done(4, "", "Another app is currently holding the xtables lock."))
    monkeypatch.setattr(sp, "run", lambda argv, **kw: run(argv))
    monkeypatch.setattr(gw.base, "pathlib_read", lambda p: "1\n")
    c = {c.name: c for c in svc.plumbing_checks()}[gc.CHECK_FORWARD_POLICY]
    assert c.ok is None, f"цепочка не прочиталась, а вердикт есть: {c}"
    assert c.detail == "не проверено: цепочка FORWARD не прочиталась", c.detail


def _unit_host(svc, monkeypatch, core_inproc, answers):
    """Проверки обвязки с ответами `systemctl show` юнита по очереди (последний — дальше)."""
    import subprocess as sp
    from awgbot.core.os.host import Done
    from awgbot.infra import gwguard
    monkeypatch.setattr(config, "GW_CLIENT_SUBNET", "10.9.1.0/24")
    base = _guard_run(core_inproc, {"tunnel_nets4": ["10.9.1.0/24"], "tg_nets4": []})
    seen = []

    def show(argv, stdin):
        seen.append(1)
        return Done(0, answers[min(len(seen), len(answers)) - 1], "")
    core_inproc.host.on(("systemctl", "show", config.GW_UNIT), show)
    monkeypatch.setattr(sp, "run", lambda argv, **kw: base(argv))
    monkeypatch.setattr(gw.base, "pathlib_read", lambda p: "1\n")
    monkeypatch.setattr(gwguard, "uplink_interface", lambda: "")
    return seen


SILENT = "ActiveState=\nUnitFileState=\nResult=\n"


def test_a_silent_unit_state_is_not_an_autostart_alarm_and_is_not_cached(svc, monkeypatch, core_inproc):
    """systemctl промолчал — проверка автозапуска не краснеет и молчание не
    ложится в кэш на 45 минут: следующий вызов спрашивает снова и видит факт."""
    seen = _unit_host(svc, monkeypatch, core_inproc,
                      [SILENT, "ActiveState=active\nUnitFileState=disabled\nResult=success\n"])
    checks = {c.name: c for c in svc.plumbing_checks()}
    assert checks[gc.CHECK_UNIT].ok is True, f"тревога без факта: {checks[gc.CHECK_UNIT]}"
    checks = {c.name: c for c in svc.plumbing_checks()}
    assert len(seen) == 2, "молчание systemctl закэшировано"
    assert checks[gc.CHECK_UNIT].ok is False and "не включён" in checks[gc.CHECK_UNIT].detail, checks[gc.CHECK_UNIT]


def test_a_silent_unit_state_after_the_cache_expired_keeps_the_previous_verdict(svc, monkeypatch, core_inproc):
    """Кэш истёк, а systemctl промолчал — ответ прежний (здесь «выключен»), а
    не «включён» по умолчанию: знание не теряется из-за одного молчания."""
    import time as _time
    seen = _unit_host(svc, monkeypatch, core_inproc,
                      ["ActiveState=active\nUnitFileState=disabled\nResult=success\n", SILENT])
    assert {c.name: c for c in svc.plumbing_checks()}[gc.CHECK_UNIT].ok is False
    real = _time.monotonic
    monkeypatch.setattr(_time, "monotonic", lambda: real() + svc._STATIC_TTL + 60)
    assert {c.name: c for c in svc.plumbing_checks()}[gc.CHECK_UNIT].ok is False, "прежний вердикт потерян"
    assert len(seen) == 2, "после истечения кэша юнит не спросили"


def test_a_drop_policy_with_unread_accepts_is_not_checked(svc, monkeypatch, core_inproc):
    """Политика прочиталась (drop), а разрешения — нет: вердикта нет, слово
    «не проверено», не «перекрывает транзит»."""
    from awgbot.infra import gwguard
    monkeypatch.setattr(gwguard, "iptables_forward_policy", lambda: "drop")
    monkeypatch.setattr(gwguard, "forward_accepts", lambda: None)
    c = _forward(svc, monkeypatch, core_inproc, "")
    assert c.ok is None and c.detail == "не проверено: цепочка FORWARD не прочиталась", c


@pytest.mark.parametrize("accepts, want", [(set(), True), (None, None)], ids=["read", "unread"])
def test_no_policy_word_is_green_only_when_the_chain_was_read(svc, monkeypatch, core_inproc, accepts, want):
    """Политики нет: цепочки FORWARD нет (ответ прочитан) — проверять нечего,
    зелёная; ответа нет вовсе — «не проверено», а не зелёная: «цепочки нет» и
    «не прочиталось» — разные вещи."""
    from awgbot.infra import gwguard
    monkeypatch.setattr(gwguard, "iptables_forward_policy", lambda: None)
    monkeypatch.setattr(gwguard, "forward_accepts", lambda: accepts)
    c = _forward(svc, monkeypatch, core_inproc, "")
    assert c.ok is want, c
    if want is None:
        assert c.detail == "не проверено: цепочка FORWARD не прочиталась", c.detail
