"""Модуль core/dns: таблица перехвата DNS пользователей и отказа DoT.

Таблицу ставит генератор обвязки поставки (`routing-host-setup.sh
--dns-table`). Держать ли её на хосте, core у себя не помнит: признак один —
файл юнита закреплённой обвязки маршрутизации
(`/etc/systemd/system/awg-bot-routing.service`). Есть юнит — core ставит
таблицу при старте, если её нет, возвращает тактом и ставит заново по
команде бота; нет юнита — не ставит и не возвращает, а команда отказывает
`unavailable{why: not_deployed}`.

Цена ошибки: перехвата нет там, где обвязка стоит, — конфиги пользователей с
публичным DNS уходят мимо резолвера, наборы VPN-транзита не наполняются,
Android Private DNS (853) обходит резолвер; перехват там, где обвязку
откатили или не разворачивали, — запросы :53 всех пользователей уходят на
адрес, где резолвера нет, и DNS пропадает у всех; генератор на каждом такте
при стоящей таблице — пересборка перехвата раз в минуту; команды гостю,
терминалу или процессу открытия резерва — чужой процесс правит DNS хоста от
root.
"""
import json
import logging

import pytest

from awgbot.common import timeouts
from awgbot.core import server
from awgbot.core.desired import Desired
from awgbot.core.dns import api as dns_api
from awgbot.core.dns import ops as dns_ops
from awgbot.core.os import host as host_mod
from awgbot.core.os.host import Done, LinuxHost
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.transport.inproc import InProc
from tests.corekit import (DNS_LIST, DNS_SCRIPT, DNS_UNIT, SCRIPTS, DnsKernel, FakeHost, Kernel, RouteKernel,
                           core_over)

pytestmark = pytest.mark.unit

READ_MAX_S = timeouts.CLASS_MS["read"] / 1000
SCRIPT_MAX_S = timeouts.CLASS_MS["script"] / 1000
NOT_DEPLOYED = ("unavailable", {"why": "not_deployed"})


def _host(*, present=False, deployed=True):
    host = FakeHost(scripts=(SCRIPTS,))
    return host, DnsKernel(host, present=present, deployed=deployed)


def _stub(built, client="agent"):
    ip = InProc(built.dispatcher, client=client, part=client, via="core")
    ip.hello()
    return remote(dns_api.Api, "dns", ip)


def _dns(host, scripts=SCRIPTS):
    return dns_ops.Dns(host, scripts)


def _desired(root):
    d = Desired(root)
    d.open()
    return d


def _dns_commands(host):
    return [c for c in host.commands() if c in (DNS_LIST, DNS_SCRIPT)]


def _on_disk(root):
    """Что лежит в каталоге принятого состояния (и рядом с ним)."""
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def test_kit_unit_path_is_the_one_core_checks():
    """Подставной юнит лежит ровно там, где его ищет core, и это путь, который
    ставит и снимает скрипт обвязки: иначе все случаи ниже проверяли бы не тот
    файл."""
    assert dns_ops.UNIT == DNS_UNIT, dns_ops.UNIT
    from tests.unit.test_routing_host_setup import SCRIPT
    text = SCRIPT.read_text(encoding="utf-8")
    assert f"UNIT={DNS_UNIT}" in text and f'run rm -f {DNS_UNIT}\n' in text, "скрипт ставит/снимает другой юнит"


# ── чтение ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("present", [True, False])
def test_presence_is_the_exit_code_of_nft_list_table(tmp_path, present):
    """Стоит ли таблица — код `nft list table inet awg_bot_dns`: 0 — да, 1 — нет.
    Чтение ничего не пишет и не зовёт генератор."""
    host, _ = _host(present=present)
    assert _stub(core_over(host, str(tmp_path), scripts=SCRIPTS)).intercept_present() is present
    assert host.commands() == [DNS_LIST], host.commands()
    assert host.kinds() == ["run"], "чтение что-то записало на хосте"
    ev = host.events[0]
    assert 0 < ev.timeout < READ_MAX_S, f"срок чтения {ev.timeout} с — не меньше класса команды"


def test_other_nft_failure_is_a_failure_not_an_absent_table(tmp_path):
    """Код nft, кроме 0 и 1 (сломанный nft, нет прав), — отказ, а не «таблицы
    нет»: иначе такт звал бы генератор на хосте, где nft не работает вовсе."""
    host, _ = _host()
    host.on(DNS_LIST, Done(2, "", "Error: Could not process rule: Operation not permitted"))
    with pytest.raises(RemoteError) as ei:
        _stub(core_over(host, str(tmp_path), scripts=SCRIPTS)).intercept_present()
    assert ei.value.name == "failed" and ei.value.data.get("cmd") == "nft", ei.value


def test_no_nft_on_the_host_is_unavailable(tmp_path):
    host, _ = _host()
    host.on(DNS_LIST, ApiError("unavailable", {"cmd": "nft"}))
    with pytest.raises(RemoteError) as ei:
        _stub(core_over(host, str(tmp_path), scripts=SCRIPTS)).intercept_present()
    assert ei.value.name == "unavailable", ei.value


# ── постановка по команде ────────────────────────────────────────────────────
@pytest.mark.parametrize("present", [False, True], ids=["no-table", "table-standing"])
def test_apply_with_the_unit_always_runs_the_generator(tmp_path, present):
    """Обвязка закреплена — команда ровно генератор из каталога скриптов с
    `--dns-table`, без ввода, из окружения — только срок ожидания своего замка, со сроком меньше класса
    «скрипт»; и когда таблица уже стоит: её ставят заново по текущим
    настройкам (бот зовёт после смены адреса резолвера пользователей, и
    прежняя таблица называет прежний адрес). Чтения перед ним нет."""
    host, kernel = _host(present=present)
    stub = _stub(core_over(host, str(tmp_path), scripts=SCRIPTS))
    assert stub.intercept_apply() is None
    assert host.commands() == [DNS_SCRIPT], host.commands()
    ev = host.events[0]
    # окружение — только срок ожидания замка генератора (меньше срока самого прогона)
    assert ev.stdin is None and ev.env == {"AWG_ROUTING_LOCK_WAIT": str(int(dns_ops.LOCK_WAIT_S))}, (ev.stdin, ev.env)
    assert 0 < int(ev.env["AWG_ROUTING_LOCK_WAIT"]) < ev.timeout, "замок ждали бы дольше, чем core даёт прогону"
    assert 0 < ev.timeout < SCRIPT_MAX_S, f"срок генератора {ev.timeout} с — отказ не успеет уйти ответом"
    assert kernel.present and kernel.runs == 1


def test_repeated_apply_runs_the_generator_each_time(tmp_path):
    """Повтор — генератор снова: команда значит «поставь сейчас», таблицу
    могли сломать руками."""
    host, kernel = _host()
    stub = _stub(core_over(host, str(tmp_path), scripts=SCRIPTS))
    stub.intercept_apply()
    stub.intercept_apply()
    assert kernel.runs == 2 and host.commands() == [DNS_SCRIPT, DNS_SCRIPT], host.commands()


@pytest.mark.parametrize("present", [False, True], ids=["no-table", "table-standing"])
def test_apply_without_the_unit_is_not_deployed_and_runs_nothing(tmp_path, present):
    """Обвязку не разворачивали или откатили — отказ `not_deployed`, генератор
    не зовётся: перехват на адрес, где резолвера нет, оставил бы без DNS всех
    пользователей. Бот этот отказ понимает как «перехвата тут и не должно
    быть»."""
    host, kernel = _host(present=present, deployed=False)
    with pytest.raises(RemoteError) as ei:
        _stub(core_over(host, str(tmp_path), scripts=SCRIPTS)).intercept_apply()
    assert (ei.value.name, ei.value.data) == NOT_DEPLOYED, ei.value
    assert host.events == [] and kernel.runs == 0, host.commands()
    assert kernel.present is present, "отказ тронул таблицу"


@pytest.mark.parametrize("fail, name", [
    (Done(1, "", "nft отверг таблицу inet awg_bot_dns — перехват DNS не поставлен"), "failed"),
    (ApiError("unavailable", {"cmd": "routing-host-setup.sh"}), "unavailable"),
    (ApiError("failed", {"cmd": "routing-host-setup.sh", "why": "timeout", "tail": ""}), "failed"),
], ids=["nft-rejected", "no-script", "timeout"])
def test_failed_generator_is_a_refusal_with_its_reason(tmp_path, fail, name):
    """Отказ генератора (nft отверг, скрипта нет на хосте, срок вышел) — отказ
    команды с причиной (хвост вывода у отвергнутой таблицы), не успех: бот
    пишет его в журнал, а не «таблица поставлена»."""
    host, kernel = _host()
    kernel.fail = fail
    with pytest.raises(RemoteError) as ei:
        _stub(core_over(host, str(tmp_path), scripts=SCRIPTS)).intercept_apply()
    assert ei.value.name == name, ei.value
    assert not kernel.present
    if isinstance(fail, Done):
        assert "nft отверг" in ei.value.data.get("tail", ""), ei.value.data
    else:
        assert ei.value.data.get("why") != "not_deployed", "отказ генератора выдан за неразвёрнутую обвязку"


def test_without_a_scripts_folder_apply_is_unavailable_and_touches_nothing(tmp_path):
    """Обвязка закреплена, а каталога скриптов у core нет — `unavailable{why:
    scripts}`, отличимый от `not_deployed`: бот пишет его в журнал как отказ,
    а не молчит."""
    host, _ = _host()
    with pytest.raises(RemoteError) as ei:
        _stub(core_over(host, str(tmp_path))).intercept_apply()
    assert (ei.value.name, ei.value.data) == ("unavailable", {"why": "scripts"}), ei.value
    assert host.events == []


def test_on_a_real_host_the_unit_file_decides_and_the_generator_runs_from_the_folder(tmp_path, monkeypatch):
    """Настоящий хост: признак — настоящий файл на диске (путь юнита уведён во
    временный каталог, системный не трогается). Файла нет — `not_deployed`,
    скрипт не запущен; файл есть, скрипта в каталоге нет — `unavailable`;
    скрипт есть — запуск с `--dns-table` (подставной скрипт пишет свои
    аргументы в файл)."""
    monkeypatch.setattr(host_mod, "PATH_ENV", "/usr/bin:/bin")
    unit = tmp_path / "systemd" / "awg-bot-routing.service"
    monkeypatch.setattr(dns_ops, "UNIT", str(unit))
    scripts = tmp_path / "install"
    scripts.mkdir()
    seen = tmp_path / "args"
    gen = scripts / "routing-host-setup.sh"
    gen.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{seen}"\n', encoding="utf-8")
    gen.chmod(0o755)
    host = LinuxHost(scripts=(str(scripts) + "/",))
    stub = _stub(core_over(host, str(tmp_path / "desired"), scripts=str(scripts) + "/"))
    with pytest.raises(RemoteError) as ei:
        stub.intercept_apply()
    assert (ei.value.name, ei.value.data) == NOT_DEPLOYED, ei.value
    assert not seen.exists(), "генератор запущен без закреплённой обвязки"
    unit.parent.mkdir()
    unit.write_text("[Unit]\n", encoding="utf-8")
    gen.rename(tmp_path / "away.sh")
    with pytest.raises(RemoteError) as ei:
        stub.intercept_apply()
    assert ei.value.name == "unavailable" and ei.value.data.get("why") != "not_deployed", ei.value
    (tmp_path / "away.sh").rename(gen)
    stub.intercept_apply()
    assert seen.read_text(encoding="utf-8") == "--dns-table\n"


# ── старт и такт: юнит есть/нет × таблица есть/нет ───────────────────────────
@pytest.mark.parametrize("present", [False, True], ids=["no-table", "table-standing"])
@pytest.mark.parametrize("step", ["settle", "check"])
def test_without_the_unit_start_and_tick_run_nothing(step, present):
    """Обвязка не закреплена — ни чтения, ни генератора, даже если таблицы
    нет: core перехват не ставит туда, где обвязки нет."""
    host, kernel = _host(present=present, deployed=False)
    getattr(_dns(host), step)()
    assert host.events == [] and kernel.runs == 0, host.commands()
    assert kernel.present is present


@pytest.mark.parametrize("step", ["settle", "check"])
def test_with_the_unit_and_the_table_only_reads(step):
    """Таблица стоит — только чтение: генератор на каждом такте пересобирал бы
    перехват раз в минуту."""
    host, kernel = _host(present=True)
    getattr(_dns(host), step)()
    assert host.commands() == [DNS_LIST] and kernel.runs == 0, host.commands()


@pytest.mark.parametrize("step", ["settle", "check"])
def test_with_the_unit_and_no_table_the_generator_puts_it_back_with_one_line(step, caplog):
    """Перезагрузка или таблицу снесли — core ставит её сам (одна строка INFO в
    журнал: на каждой загрузке это штатно, не предупреждение), не дожидаясь бота;
    следующий такт уже только читает."""
    host, kernel = _host()
    dns = _dns(host)
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        getattr(dns, step)()
    assert host.commands() == [DNS_LIST, DNS_SCRIPT], host.commands()
    assert kernel.present
    said = [r for r in caplog.records if "перехвата DNS" in r.getMessage()]
    assert [r.levelno for r in said] == [logging.INFO], caplog.text
    before = len(host.commands())
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        dns.check()
    assert host.commands()[before:] == [DNS_LIST], "вернувшаяся таблица пересобирается каждым тактом"
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING], "предупреждение на стоящей таблице"


def test_rollback_by_the_script_while_core_runs_does_not_bring_the_table_back(tmp_path, caplog):
    """Сторож отката. Обвязка стояла, бот заказал таблицу; человек делает
    `routing-host-setup.sh --rollback` при живом core: скрипт снимает юнит, а
    потом таблицу. Следующие такты таблицу не возвращают и ничего не читают:
    вернувшийся перехват вёл бы :53 всех пользователей на адрес, где откат
    только что снял резолвер."""
    host, kernel = _host()
    built = core_over(host, str(tmp_path), scripts=SCRIPTS)
    _stub(built).intercept_apply()
    built.check()
    assert kernel.runs == 1 and kernel.present
    kernel.undeploy()                           # откат: юнит снят …
    mark = len(host.events)
    built.check()                               # … такт посреди отката — таблица ещё стоит
    kernel.reboot()                             # … и последним шагом снята таблица
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        built.check()
        built.check()
        built.restore()                         # и перезапуск core после отката:
        built.settle()                          # старт и отложенное до сокета
    touched = [e.argv for e in host.events[mark:] if e.argv in (DNS_LIST, DNS_SCRIPT)]
    assert touched == [], f"core трогал таблицу перехвата после отката: {touched}"
    assert kernel.runs == 1 and not kernel.present, "core вернул таблицу после отката обвязки"
    assert "перехвата DNS" not in caplog.text, caplog.text


def test_unit_appearing_later_makes_the_next_tick_put_the_table(tmp_path):
    """Обвязку развернули при работающем core (`--apply` и `--install-unit`) —
    следующий такт ставит таблицу сам: ждать перезагрузки или старта бота не
    нужно."""
    host, kernel = _host(deployed=False)
    built = core_over(host, str(tmp_path), scripts=SCRIPTS)
    built.check()
    assert kernel.runs == 0 and not kernel.present
    kernel.deploy()
    built.check()
    assert kernel.present and kernel.runs == 1, host.commands()


def test_tick_without_a_scripts_folder_is_unavailable_only_where_the_unit_is():
    """Каталога скриптов нет: с юнитом и без таблицы такт отказывает
    `unavailable{why: scripts}` (в журнал); без юнита — тихо, генератор и не
    нужен."""
    host, kernel = _host()
    with pytest.raises(ApiError) as ei:
        _dns(host, None).check()
    assert (ei.value.name, ei.value.data) == ("unavailable", {"why": "scripts"})
    assert kernel.runs == 0
    quiet, _ = _host(deployed=False)
    _dns(quiet, None).check()
    assert quiet.events == []


def test_a_failing_generator_in_the_tick_does_not_stop_the_other_modules(tmp_path):
    """Такт общий: отказ генератора перехвата не отменяет такта блокировок и
    транзита (через `server.build` и `Core.check`) — и сам поднимается наверх,
    чтобы попасть в журнал."""
    root = tmp_path / "desired"
    first = FakeHost(scripts=(SCRIPTS,))
    RouteKernel(first, other=Kernel(first).nft_load)
    DnsKernel(first, deployed=True)
    ip = InProc(core_over(first, str(root), scripts=SCRIPTS).dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    ip.call("route.dst_ensure", {"name": "vpn_u2"})
    ip.call("fw.drop_put", {"addrs": ["10.8.1.7"], "gen": 1})
    ip.call("dns.intercept_apply", {})
    host = FakeHost(scripts=(SCRIPTS,))                  # перезагрузка: в ядре нет ничего
    blocks = Kernel(host)
    route = RouteKernel(host, other=blocks.nft_load)
    dns = DnsKernel(host, deployed=True)
    dns.fail = Done(1, "", "nft отверг таблицу inet awg_bot_dns")
    built = core_over(host, str(root), scripts=SCRIPTS)
    with pytest.raises(ApiError) as ei:
        built.check()
    assert ei.value.data.get("cmd") == "routing-host-setup.sh", ei.value
    assert route.table and "vpn_u2" in route.sets, "отказ перехвата отменил такт транзита"
    assert blocks.set == ["10.8.1.7"], "отказ перехвата отменил такт блокировок"
    assert dns.runs == 1


# ── у себя core ничего не помнит ─────────────────────────────────────────────
def test_the_module_writes_nothing_to_the_accepted_state(tmp_path):
    """Постановка, старт и такт не оставляют в каталоге принятого состояния ни
    файла и ничего не пишут на хосте: второй источник истины («перехват
    заказан») пережил бы откат обвязки скриптом, который о нём не знает."""
    root = tmp_path / "desired"
    host, kernel = _host()
    built = core_over(host, str(root), scripts=SCRIPTS)
    before = _on_disk(tmp_path)
    stub = _stub(built)
    stub.intercept_apply()
    kernel.reboot()
    built.restore()
    built.settle()
    kernel.reboot()
    built.check()
    assert kernel.runs == 3, host.commands()
    assert _on_disk(tmp_path) == before, f"модуль dns что-то записал: {_on_disk(tmp_path)}"
    assert "write" not in host.kinds(), [e.path for e in host.events if e.kind == "write"]
    assert not [n for n in _desired(root).names() if n.startswith("dns")], _desired(root).names()


def test_a_leftover_mark_from_an_earlier_build_decides_nothing(tmp_path):
    """Файл отметки «перехват заказан» промежуточной сборки, оставшийся в
    каталоге, ничего не значит: без юнита старт и такт таблицу не ставят."""
    root = tmp_path / "desired"
    root.mkdir(mode=0o700)
    (root / "dns.intercept.json").write_text(json.dumps({"body": {"on": True}, "gen": 1}), encoding="utf-8")
    host, kernel = _host(deployed=False)
    built = core_over(host, str(root), scripts=SCRIPTS)
    built.restore()
    built.settle()
    built.check()
    touched = _dns_commands(host)
    assert kernel.runs == 0 and not kernel.present and touched == [], host.commands()


# ── кто может ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("client", ["guest", "cli", "open"])
@pytest.mark.parametrize("op", ["dns.intercept_present", "dns.intercept_apply"])
def test_dns_does_not_exist_for_other_classes(tmp_path, client, op):
    """Гостю, терминалу и процессу открытия резерва операций перехвата нет —
    отказ тот же, что у несуществующей, хост не тронут (и на хосте с
    закреплённой обвязкой)."""
    host, kernel = _host()
    ip = InProc(core_over(host, str(tmp_path), scripts=SCRIPTS).dispatcher, client=client, part=client, via="core")
    ip.hello()
    with pytest.raises(RemoteError) as ei:
        ip.call(op, {})
    assert ei.value.name == "unknown_op" and ei.value.data.get("op") == op, ei.value
    assert host.events == [] and kernel.runs == 0


@pytest.mark.parametrize("deployed", [True, False], ids=["unit", "no-unit"])
def test_build_carries_dns_and_its_steps(tmp_path, deployed):
    """Модуль в диспетчере сборки и в общих шагах после сокета и такта: новая
    сборка (перезапуск core) над хостом без таблицы ставит её `Core.settle` и
    возвращает `Core.check` — только там, где лежит юнит обвязки. `Core.restore`
    (до открытия сокета) генератор не зовёт и таблицу даже не читает: генератор
    идёт до минуты, а бот ждёт сокет секунды."""
    host, kernel = _host(deployed=deployed)
    built = server.build(host, _desired(tmp_path), scripts=SCRIPTS)
    built.restore()
    assert _dns_commands(host) == [] and kernel.runs == 0, f"старт до сокета трогал перехват: {host.commands()}"
    built.settle()
    assert kernel.present is deployed, host.commands()
    kernel.reboot()
    built.check()
    assert kernel.present is deployed and kernel.runs == (2 if deployed else 0), host.commands()
