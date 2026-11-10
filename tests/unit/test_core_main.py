"""Процесс core (core/main.py): окружение юнита, подъём над хостом, остановка.

Цена ошибки: негодный путь сокета или uid агента, принятый молча, — сокет root
не там, где его ждёт агент, или команды root от чужого пользователя. Старт,
который падает из-за того, что набор блокировок не встал, — core не слушает
вовсе, и агент не может ничего: ни поставить блокировки, ни узнать о сбое.
Каталог принятого состояния, открытый остальным, — список блокировок читает
и правит кто угодно на хосте. Сокет, не снятый при остановке, — следующий
старт спотыкается о чужой файл.
"""
import asyncio
import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from awgbot.core import main as core_main
from awgbot.core import tick
from awgbot.core.os import host as host_mod
from awgbot.proto.transport.sync import SyncClient
from tests.corekit import hostless_core_argv
from tests.protokit import sock_dir

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
# файл списков резолвера и его служба — умолчания процесса (в этих тестах core их не трогает: списков нет)
_DNS = {"dnsmasq_conf": "/etc/dnsmasq.d/awgbot-routing.conf", "dnsmasq_unit": "dnsmasq"}


# ── окружение ────────────────────────────────────────────────────────────────
def test_settings_defaults():
    assert core_main.settings({}) == core_main.Settings(
        sock="/run/awg-core/core.sock", state=Path("/var/lib/awg-core"), scripts="/opt/awg-bot/install/",
        awg_dir="/etc/amnezia/amneziawg", dnsmasq_conf="/etc/dnsmasq.d/awgbot-routing.conf",
        dnsmasq_unit="dnsmasq", agent_uid=0, sock_gid=None)


def test_settings_take_every_value_from_the_environment():
    got = core_main.settings({"AWG_CORE_SOCK": "/run/x/c.sock", "AWG_CORE_STATE": "/srv/core",
                              "AWG_CORE_SCRIPTS": "/opt/b/install/", "AWG_CORE_AGENT_UID": "991",
                              "AWG_CORE_SOCK_GID": "992", "AWG_CORE_AWG_DIR": "/srv/awg",
                              "AWG_CORE_DNSMASQ_CONF": "/srv/dnsmasq.d/lists.conf",
                              "AWG_CORE_DNSMASQ_UNIT": "dnsmasq@users.service"})
    assert got == core_main.Settings(sock="/run/x/c.sock", state=Path("/srv/core"), scripts="/opt/b/install/",
                                     awg_dir="/srv/awg", dnsmasq_conf="/srv/dnsmasq.d/lists.conf",
                                     dnsmasq_unit="dnsmasq@users.service", agent_uid=991, sock_gid=992), got


def test_the_installer_path_has_a_default_and_comes_from_the_environment():
    """Установщик поставки (`awg-bot`) core запускает помощником, полным путём:
    по умолчанию — общая команда в каталоге программ администратора; путь не
    полный — процесс не стартует."""
    from awgbot.core.os.programs import AWG_BOT
    assert core_main.settings({}).awg_bot == AWG_BOT == "/usr/local/bin/awg-bot"
    assert core_main.settings({"AWG_CORE_AWG_BOT": "/opt/awg-bot/awg-bot.sh"}).awg_bot == "/opt/awg-bot/awg-bot.sh"
    for bad in ("awg-bot", "/usr/local/bin/../bin/awg-bot", ""):
        with pytest.raises(ValueError, match="AWG_CORE_AWG_BOT"):
            core_main.settings({"AWG_CORE_AWG_BOT": bad})


@pytest.mark.parametrize("value", ["", "-dnsmasq", ".dnsmasq", "dns masq", "dnsmasq;reboot", "dnsmasq\n",
                                   "dns/masq", "$(id)", "d" * 65, "днс"])
def test_bad_resolver_unit_name_is_value_error(value):
    """Имя службы резолвера идёт строкой в `systemctl restart` от root: имя,
    начинающееся с дефиса, стало бы ключом команды, а не службой; прочее не по
    форме — признак подмены настроек. Процесс не должен стартовать с ним."""
    with pytest.raises(ValueError, match="AWG_CORE_DNSMASQ_UNIT"):
        core_main.settings({"AWG_CORE_DNSMASQ_UNIT": value})


def test_the_longest_unit_name_is_accepted():
    """64 знака — граница формы: длиннее отказ, ровно столько — годится."""
    assert core_main.settings({"AWG_CORE_DNSMASQ_UNIT": "d" * 64}).dnsmasq_unit == "d" * 64


def test_scripts_folder_gets_a_trailing_slash():
    assert core_main.settings({"AWG_CORE_SCRIPTS": "/opt/b/install"}).scripts == "/opt/b/install/"


def test_other_variables_are_not_read():
    assert core_main.settings({"AWG_BOT_CONF_DIR": "x", "ADMIN_ID": "y"}) == core_main.settings({})


@pytest.mark.parametrize("key", ["AWG_CORE_SOCK", "AWG_CORE_STATE", "AWG_CORE_SCRIPTS", "AWG_CORE_AWG_DIR",
                                 "AWG_CORE_DNSMASQ_CONF"])
@pytest.mark.parametrize("value", ["run/core.sock", "./core.sock", "/run/../etc/core.sock", "/run/a/../core.sock",
                                   "/run/a\0b", "", "/run//core.sock", "/run/./core.sock"])
def test_bad_paths_are_value_error(key, value):
    with pytest.raises(ValueError):
        core_main.settings({key: value})


@pytest.mark.parametrize("key", ["AWG_CORE_AGENT_UID", "AWG_CORE_SOCK_GID"])
@pytest.mark.parametrize("value", ["x", "-1", "+1", "12345678901", "١٢", "²", "1.0", "", " 1", "0x10"])
def test_bad_numbers_are_value_error(key, value):
    with pytest.raises(ValueError):
        core_main.settings({key: value})


def test_ten_digit_uid_is_accepted():
    assert core_main.settings({"AWG_CORE_AGENT_UID": "4294967294"}).agent_uid == 4294967294


# ── serve на временных каталогах ─────────────────────────────────────────────
async def _until(cond, deadline=10.0):
    end = time.monotonic() + deadline
    while not cond():
        assert time.monotonic() < end, "условие не наступило в срок"
        await asyncio.sleep(0.01)


@pytest.fixture
def no_programs(tmp_path, monkeypatch):
    """Настоящий хост, но программ `nft` и `iptables` на нём нет: системный путь
    поиска указывает в пустой каталог (хост тестов не трогается, даже если
    тесты идут от root на машине с nft)."""
    empty = tmp_path / "bin"
    empty.mkdir()
    monkeypatch.setattr(host_mod, "PATH_ENV", str(empty))


async def test_serve_starts_without_nft_answers_and_stops_cleanly(tmp_path, no_programs, caplog):
    """Принятый список лежит заранее, `nft` нет: восстановление — запись в
    журнал, core всё равно слушает и отдаёт принятое; остановка снимает сокет
    и такт."""
    state = tmp_path / "state"
    (state / "desired").mkdir(parents=True, mode=0o755)
    os.chmod(state / "desired", 0o755)
    (state / "desired" / "fw.drop.json").write_text('{"body":["10.8.1.9","10.8.1.7"],"gen":3}')
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        conf = core_main.Settings(sock=path, state=state, scripts=str(tmp_path) + "/",
                                  awg_dir=str(tmp_path / "awg"), **_DNS, agent_uid=os.getuid(), sock_gid=None)
        stop = asyncio.Event()
        with caplog.at_level(logging.INFO, logger="awgbot.core"):
            task = asyncio.ensure_future(core_main.serve(conf, stop))
            await _until(lambda: os.path.exists(path) or task.done())
            assert not task.done(), f"core не поднялся: {task.exception() if task.done() else ''}"
            c = SyncClient(path, part="agent", via="core")
            try:
                wire, _ = await asyncio.to_thread(c.call, "fw.drop_get", {})
            finally:
                c.close()
            assert wire == {"gen": 3, "addrs": ["10.8.1.7", "10.8.1.9"]}, wire
            stop.set()
            await asyncio.wait_for(task, 10)
        assert not os.path.exists(path), "сокет не снят при остановке"
    left = [t for t in asyncio.all_tasks() if getattr(t.get_coro(), "cr_code", None) is tick.run.__code__]
    assert left == [], "задача такта пережила остановку"
    assert (state / "desired").stat().st_mode & 0o777 == 0o700, oct((state / "desired").stat().st_mode)
    failed = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(failed) == 1, f"сбой восстановления не записан: {caplog.text}"
    # отказ хоста — одной строкой с именем отказа: трасса о нём ничего не скажет
    assert failed[0].exc_info is None and "unavailable" in failed[0].getMessage(), caplog.text


async def test_unexpected_restore_failure_keeps_the_traceback_and_core_still_listens(tmp_path, no_programs,
                                                                                    caplog, monkeypatch):
    """Не отказ хоста, а ошибка в самом коде восстановления: её причина видна
    только по трассе — трасса остаётся. Core и тогда поднимается."""
    built = core_main.server.build

    def build(host, desired, **kw):
        core = built(host, desired, **kw)

        def restore():
            raise RuntimeError("ошибка в коде восстановления")

        return type(core)(core.dispatcher, restore, core.check)

    monkeypatch.setattr(core_main.server, "build", build)
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        conf = core_main.Settings(sock=path, state=tmp_path / "state", scripts=str(tmp_path) + "/",
                                  awg_dir=str(tmp_path / "awg"), **_DNS, agent_uid=os.getuid(), sock_gid=None)
        stop = asyncio.Event()
        with caplog.at_level(logging.INFO, logger="awgbot.core"):
            task = asyncio.ensure_future(core_main.serve(conf, stop))
            await _until(lambda: os.path.exists(path) or task.done())
            assert not task.done(), f"core не поднялся: {task.exception() if task.done() else ''}"
            stop.set()
            await asyncio.wait_for(task, 10)
    failed = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(failed) == 1 and failed[0].exc_info and failed[0].exc_info[0] is RuntimeError, caplog.text


async def test_serve_creates_the_desired_folder_closed(tmp_path, no_programs):
    state = tmp_path / "fresh"
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        conf = core_main.Settings(sock=path, state=state, scripts=str(tmp_path) + "/",
                                  awg_dir=str(tmp_path / "awg"), **_DNS, agent_uid=os.getuid(), sock_gid=None)
        stop = asyncio.Event()
        task = asyncio.ensure_future(core_main.serve(conf, stop))
        await _until(lambda: os.path.exists(path) or task.done())
        stop.set()
        await asyncio.wait_for(task, 10)
    assert (state / "desired").stat().st_mode & 0o777 == 0o700
    assert list((state / "desired").iterdir()) == [], "без команд core записал принятое"


async def test_serve_reads_interface_configs_from_the_named_awg_dir(tmp_path, no_programs):
    """Каталог конфигов AWG из окружения доходит до модуля интерфейсов: core
    читает `<AWG_CORE_AWG_DIR>/<имя>.conf`. Иначе при `conf_dir`, отличном от
    умолчания, core правил бы пиров в файле, которого бот не читает (или не
    нашёл бы интерфейса вовсе), и устройства молча не подключались бы."""
    awg_dir = tmp_path / "awg"
    awg_dir.mkdir()
    peer = "A" * 43 + "="
    (awg_dir / "awg0.conf").write_text(f"[Interface]\nPrivateKey = {'B' * 43}=\n\n"
                                       f"[Peer]\nPublicKey = {peer}\nAllowedIPs = 10.8.1.7/32\n")
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        conf = core_main.Settings(sock=path, state=tmp_path / "state", scripts=str(tmp_path) + "/",
                                  awg_dir=str(awg_dir), **_DNS, agent_uid=os.getuid(), sock_gid=None)
        stop = asyncio.Event()
        task = asyncio.ensure_future(core_main.serve(conf, stop))
        await _until(lambda: os.path.exists(path) or task.done())
        assert not task.done(), f"core не поднялся: {task.exception() if task.done() else ''}"
        c = SyncClient(path, part="agent", via="core")
        try:
            wire, _ = await asyncio.to_thread(c.call, "iface.conf_peers", {"iface": "awg0"})
        finally:
            c.close()
            stop.set()
            await asyncio.wait_for(task, 10)
    assert wire == [{"pub": peer, "ips": ["10.8.1.7/32"], "allowed": ["10.8.1.7/32"]}], \
        f"core читал не тот каталог: {wire}"


# ── процесс целиком ──────────────────────────────────────────────────────────
def _env(**kw):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AWG_BOT_", "AWG_CORE_"))}
    env.update(PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1", **kw)
    return env


def _lines(text):
    return [ln for ln in text.splitlines() if ln.strip()]


@pytest.mark.parametrize("bad", [{"AWG_CORE_AGENT_UID": "-1"}, {"AWG_CORE_SOCK": "core.sock"},
                                 {"AWG_CORE_AWG_DIR": "etc/amnezia"}, {"AWG_CORE_AWG_DIR": "/etc/../amnezia"},
                                 {"AWG_CORE_DNSMASQ_CONF": "awgbot-routing.conf"},
                                 {"AWG_CORE_DNSMASQ_UNIT": "--no-block"}])
def test_process_with_bad_environment_exits_2_with_one_line(tmp_path, bad):
    r = subprocess.run([sys.executable, "-m", "awgbot", "core"], cwd=tmp_path, capture_output=True, text=True,
                       timeout=60, env=_env(AWG_CORE_STATE=str(tmp_path / "st"), **bad))
    assert r.returncode == 2, f"код {r.returncode}\n{r.stderr[-2000:]}"
    assert len(_lines(r.stderr)) == 1 and "Traceback" not in r.stderr, r.stderr[-2000:]
    assert not (tmp_path / "st").exists(), "при негодном окружении core создал каталог состояния"


def test_process_without_socket_folder_exits_1_with_one_line(tmp_path):
    r = subprocess.run(hostless_core_argv(sys.executable), cwd=tmp_path, capture_output=True, text=True,
                       timeout=60, env=_env(AWG_CORE_STATE=str(tmp_path / "st"),
                                            AWG_CORE_SOCK=str(tmp_path / "нет" / "core.sock"),
                                            AWG_CORE_SCRIPTS=str(tmp_path) + "/"))
    assert r.returncode == 1, f"код {r.returncode}\n{r.stderr[-2000:]}"
    assert len(_lines(r.stderr)) == 1 and "Traceback" not in r.stderr, r.stderr[-2000:]


def test_process_starts_and_stops_on_sigterm_with_code_0(tmp_path):
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        proc = subprocess.Popen(hostless_core_argv(sys.executable), cwd=tmp_path,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env=_env(AWG_CORE_STATE=str(tmp_path / "st"), AWG_CORE_SOCK=path,
                                         AWG_CORE_SCRIPTS=str(tmp_path) + "/",
                                         AWG_CORE_AGENT_UID=str(os.getuid())))
        try:
            end = time.monotonic() + 30
            while not os.path.exists(path) and proc.poll() is None and time.monotonic() < end:
                time.sleep(0.02)
            assert os.path.exists(path), f"сокет не появился: код {proc.poll()}"
            proc.send_signal(signal.SIGTERM)
            _, err = proc.communicate(timeout=15)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate(timeout=10)
        assert proc.returncode == 0, f"код {proc.returncode}\n{err[-2000:]}"
        assert "Traceback" not in err, err[-2000:]
        assert not os.path.exists(path), "файл сокета остался после SIGTERM"


# ── остановка: что модули сохраняют напоследок ───────────────────────────────
def _with_stop(monkeypatch, stop_fn):
    """Сборка core, у которой остановка — `stop_fn`; остальное как есть."""
    built = core_main.server.build

    def build(host, desired, **kw):
        core = built(host, desired, **kw)
        return type(core)(core.dispatcher, core.restore, core.check, stop_fn)

    monkeypatch.setattr(core_main.server, "build", build)


async def _serve_and_stop(tmp_path):
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        conf = core_main.Settings(sock=path, state=tmp_path / "state", scripts=str(tmp_path) + "/",
                                  awg_dir=str(tmp_path / "awg"), **_DNS, agent_uid=os.getuid(), sock_gid=None)
        stop = asyncio.Event()
        task = asyncio.ensure_future(core_main.serve(conf, stop))
        await _until(lambda: os.path.exists(path) or task.done())
        assert not task.done(), f"core не поднялся: {task.exception() if task.done() else ''}"
        stop.set()
        await asyncio.wait_for(task, 10)
        assert not os.path.exists(path), "сокет не снят"


async def test_serve_calls_core_stop_once_on_stop(tmp_path, no_programs, monkeypatch):
    """Снимок наученного транзита делается при остановке — один раз."""
    calls = []
    _with_stop(monkeypatch, lambda: calls.append("stop"))
    await _serve_and_stop(tmp_path)
    assert calls == ["stop"], calls


async def test_failing_core_stop_does_not_hold_the_stop(tmp_path, no_programs, monkeypatch, caplog):
    def stop():
        raise RuntimeError("снимок не записан")
    _with_stop(monkeypatch, stop)
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        await _serve_and_stop(tmp_path)
    failed = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(failed) == 1 and failed[0].exc_info and failed[0].exc_info[0] is RuntimeError, caplog.text
    assert any("core остановлен" in r.getMessage() for r in caplog.records), caplog.text


def test_process_with_failing_stop_still_exits_0_on_sigterm(tmp_path):
    """Сбой сохранения при остановке — строка в журнал, а юнит видит обычную
    остановку (код 0): иначе systemd считал бы каждую остановку аварией."""
    argv = hostless_core_argv(sys.executable)
    argv[-1] = ("import awgbot.core.route.ops as ops\n"
                "def stop(self):\n"
                "    raise RuntimeError('сохранение сорвалось')\n"
                "ops.Route.stop = stop\n") + argv[-1]
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        proc = subprocess.Popen(argv, cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env=_env(AWG_CORE_STATE=str(tmp_path / "st"), AWG_CORE_SOCK=path,
                                         AWG_CORE_SCRIPTS=str(tmp_path) + "/",
                                         AWG_CORE_AGENT_UID=str(os.getuid())))
        try:
            end = time.monotonic() + 30
            while not os.path.exists(path) and proc.poll() is None and time.monotonic() < end:
                time.sleep(0.02)
            assert os.path.exists(path), f"сокет не появился: код {proc.poll()}"
            proc.send_signal(signal.SIGTERM)
            _, err = proc.communicate(timeout=15)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate(timeout=10)
        assert proc.returncode == 0, f"код {proc.returncode}\n{err[-2000:]}"
        assert "сохранение сорвалось" in err and "core остановлен" in err, err[-2000:]
        assert not os.path.exists(path)


# ── каталог скриптов: от окружения до модуля перехвата DNS ───────────────────
async def test_serve_hands_the_scripts_folder_to_the_build(tmp_path, no_programs, monkeypatch):
    """Каталог скриптов из настроек процесса доходит до сборки: без него
    модуль перехвата DNS отказывал бы `unavailable`, и таблица не вставала бы
    ни по команде бота, ни после перезагрузки."""
    seen = []
    built = core_main.server.build

    def build(host, desired, **kw):
        seen.append(kw.get("scripts"))
        return built(host, desired, **kw)
    monkeypatch.setattr(core_main.server, "build", build)
    await _serve_and_stop(tmp_path)
    assert seen == [str(tmp_path) + "/"], seen


async def test_serve_hands_the_resolver_file_and_unit_to_the_build(tmp_path, no_programs, monkeypatch):
    """Файл списков и служба резолвера из окружения доходят до сборки: иначе
    core писал бы списки в файл по умолчанию и перезапускал службу по
    умолчанию, а резолвер с другим именем из настроек бота так и жил бы со
    старыми списками."""
    seen = []
    built = core_main.server.build

    def build(host, desired, **kw):
        seen.append((kw.get("dnsmasq_conf"), kw.get("dnsmasq_unit")))
        return built(host, desired, **kw)
    monkeypatch.setattr(core_main.server, "build", build)
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        conf = core_main.Settings(sock=path, state=tmp_path / "state", scripts=str(tmp_path) + "/",
                                  awg_dir=str(tmp_path / "awg"), dnsmasq_conf="/srv/dnsmasq.d/lists.conf",
                                  dnsmasq_unit="dnsmasq@users", agent_uid=os.getuid(), sock_gid=None)
        stop = asyncio.Event()
        task = asyncio.ensure_future(core_main.serve(conf, stop))
        await _until(lambda: os.path.exists(path) or task.done())
        assert not task.done(), f"core не поднялся: {task.exception() if task.done() else ''}"
        stop.set()
        await asyncio.wait_for(task, 10)
    assert seen == [("/srv/dnsmasq.d/lists.conf", "dnsmasq@users")], seen


@pytest.mark.parametrize("deployed", [True, False], ids=["unit", "no-unit"])
async def test_serve_puts_the_dns_table_back_only_where_the_routing_unit_is(tmp_path, monkeypatch, deployed):
    """Старт процесса над хостом без таблицы перехвата (перезагрузка, живой
    хост после обновления): лежит файл юнита обвязки маршрутизации — генератор
    из каталога скриптов юнита запускается с `--dns-table`; файла нет — не
    запускается вовсе. Хост настоящий (`LinuxHost`, файл проверяется на
    диске); путь юнита уведён во временный каталог, чтобы не писать в
    системный, а `nft` — подставной с кодом 1 («таблицы нет»)."""
    from awgbot.core.dns import ops as dns_ops
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "nft").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")       # таблицы нет
    (bin_dir / "nft").chmod(0o755)
    monkeypatch.setattr(host_mod, "PATH_ENV", f"{bin_dir}:/usr/bin:/bin")
    unit = tmp_path / "systemd" / "awg-bot-routing.service"
    unit.parent.mkdir()
    if deployed:
        unit.write_text("[Unit]\n", encoding="utf-8")
    monkeypatch.setattr(dns_ops, "UNIT", str(unit))
    scripts = tmp_path / "install"
    scripts.mkdir()
    seen = tmp_path / "ran"
    gen = scripts / "routing-host-setup.sh"
    gen.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{seen}"\n', encoding="utf-8")
    gen.chmod(0o755)
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        conf = core_main.Settings(sock=path, state=tmp_path / "state", scripts=str(scripts) + "/",
                                  awg_dir=str(tmp_path / "awg"), **_DNS, agent_uid=os.getuid(), sock_gid=None)
        stop = asyncio.Event()
        task = asyncio.ensure_future(core_main.serve(conf, stop))
        await _until(lambda: os.path.exists(path) or task.done())
        assert not task.done(), f"core не поднялся: {task.exception() if task.done() else ''}"
        stop.set()
        await asyncio.wait_for(task, 10)
    if deployed:
        assert seen.exists() and seen.read_text(encoding="utf-8").splitlines()[0] == "--dns-table", \
            "старт не вернул таблицу перехвата генератором из каталога скриптов"
    else:
        assert not seen.exists(), "старт поставил перехват на хосте без закреплённой обвязки"


# ── каталог конфигов AWG: доверенный или никакой ─────────────────────────────
# Директивы конфига интерфейса (PreUp, PostUp) исполняются при подъёме от root.
# Каталог конфигов, в который может писать кто-то кроме root, — его команды от
# имени core. Путь к каталогу пишет в юнит установщик из настроек бота, а их
# пишет бот: проверка — у самого core, на старте, по настоящему пути.
@pytest.fixture(autouse=True)
def _sound_above_tmp(tmp_path, monkeypatch):
    """Каталоги НАД временным каталогом теста — среда прогона, а не предмет
    проверки: базовый каталог набора бывает открыт на запись группе (стенд), и
    тогда `trusted_dir` отказывал бы из-за него, а тесты отказа проходили бы не
    по своей причине. Для этих каталогов запись группы и остальных скрыта; сам
    временный каталог и всё под ним — как есть."""
    real = os.lstat
    above, here = set(), os.path.realpath(tmp_path)
    while os.path.dirname(here) != here:
        here = os.path.dirname(here)
        above.add(here)

    def lstat(path, *args, **kw):
        st = real(path, *args, **kw)
        if isinstance(path, (str, os.PathLike)) and os.path.abspath(os.fspath(path)) in above \
                and st.st_mode & 0o022 and not st.st_mode & 0o1000:
            return os.stat_result((st.st_mode & ~0o022, *st[1:10]))
        return st

    monkeypatch.setattr(os, "lstat", lstat)


def _dir(path: Path, mode: int) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, mode)
    return path


def test_trusted_dir_accepts_an_own_closed_folder_and_one_not_created_yet(tmp_path):
    """Свой каталог без записи для группы и остальных — годится; каталога ещё
    нет — проверять нечего (появится — проверит следующий старт), годятся его
    родители."""
    core_main.trusted_dir(str(_dir(tmp_path / "awg", 0o755)))
    core_main.trusted_dir(str(tmp_path / "not-yet" / "awg"))
    core_main.trusted_dir("/etc/amnezia/amneziawg")              # умолчание на машине без AWG


@pytest.mark.parametrize("mode", [0o775, 0o757, 0o777, 0o722])
def test_trusted_dir_refuses_a_folder_writable_by_group_or_others(tmp_path, mode):
    awg = _dir(tmp_path / "awg", mode)
    with pytest.raises(ValueError, match="на запись"):
        core_main.trusted_dir(str(awg))


def test_trusted_dir_refuses_a_writable_parent(tmp_path):
    """Каталог закрыт, а родитель пишется группой: кто пишет в родителя, тот
    подменяет сам каталог (переименованием) — проверяются все уровни."""
    parent = _dir(tmp_path / "open", 0o775)
    awg = _dir(parent / "awg", 0o700)
    with pytest.raises(ValueError, match="на запись"):
        core_main.trusted_dir(str(awg))


def test_trusted_dir_refuses_a_foreign_owner(tmp_path, monkeypatch):
    """Каталог чужого пользователя (не root и не сам процесс) — отказ, даже
    закрытый: владелец пишет в него когда хочет. Чужой владелец изображён
    подменой номера своего пользователя."""
    awg = _dir(tmp_path / "awg", 0o700)
    me = os.geteuid()
    if me == 0:
        pytest.skip("от root любой каталог временной ФС — свой или root")
    monkeypatch.setattr(core_main.os, "geteuid", lambda: me + 1)
    with pytest.raises(ValueError, match="чужой владелец"):
        core_main.trusted_dir(str(awg))


def test_trusted_dir_follows_a_link_to_the_real_folder(tmp_path):
    """Ссылка на открытый каталог — проверяется настоящий каталог, а не
    ссылка: иначе закрытая ссылка прятала бы каталог, куда пишет кто угодно."""
    real = _dir(tmp_path / "real", 0o777)
    link = tmp_path / "awg"
    link.symlink_to(real)
    with pytest.raises(ValueError, match="на запись"):
        core_main.trusted_dir(str(link))


def test_trusted_dir_refuses_a_link_that_lies_in_a_writable_folder(tmp_path):
    """Ссылка на закрытый каталог, а сама ссылка лежит в каталоге, куда пишет
    группа. Core работает по пути из окружения, то есть через ссылку: кто пишет
    в её каталог, тот после проверки на старте перенаправит ссылку в свой
    каталог — и core будет поднимать интерфейсы с его PostUp. Проверка
    настоящего пути этого не видит: уровни пути самой ссылки тоже обязаны
    быть закрыты."""
    real = _dir(tmp_path / "real", 0o700)
    shared = _dir(tmp_path / "shared", 0o775)
    link = shared / "awg"
    link.symlink_to(real)
    with pytest.raises(ValueError):
        core_main.trusted_dir(str(link))


def test_trusted_dir_accepts_a_sticky_world_writable_parent(tmp_path):
    """Родитель с липким битом (как /tmp): чужие в нём могут создавать свои
    имена, но не переименовать и не удалить чужой каталог — годится."""
    sticky = _dir(tmp_path / "tmp", 0o1777)
    core_main.trusted_dir(str(_dir(sticky / "awg", 0o700)))


def test_trusted_dir_refuses_a_sticky_world_writable_folder_itself(tmp_path):
    """Сам каталог конфигов с липким битом и записью для всех — отказ: липкий
    бит не даёт трогать чужие файлы, но любой может положить НОВЫЙ
    `<имя>.conf` со своим PostUp, и core считал бы его конфигом интерфейса."""
    awg = _dir(tmp_path / "awg", 0o1777)
    with pytest.raises(ValueError, match="на запись"):
        core_main.trusted_dir(str(awg))


def test_trusted_dir_gives_back_the_real_folder(tmp_path):
    """Отдаётся настоящий путь: core дальше работает по нему, и ссылку, которую
    перенаправили после проверки, он уже не читает."""
    real = _dir(tmp_path / "real", 0o700)
    link = tmp_path / "awg"
    link.symlink_to(real)
    assert core_main.trusted_dir(str(link)) == os.path.realpath(real)


def test_trusted_dir_refuses_a_real_path_through_a_writable_folder(tmp_path):
    """Названный путь закрыт, а настоящий проходит через каталог, куда пишет
    группа: кто пишет туда, тот подменяет каталог конфигов переименованием.
    Проверяются звенья обоих путей."""
    shared = _dir(tmp_path / "shared", 0o775)
    real = _dir(shared / "awg", 0o700)
    closed = _dir(tmp_path / "closed", 0o700)
    link = closed / "awg"
    link.symlink_to(real)
    with pytest.raises(ValueError, match="на запись"):
        core_main.trusted_dir(str(link))


def test_main_runs_by_the_real_folder_not_by_the_link(tmp_path, monkeypatch):
    """`main()` подменяет каталог конфигов в настройках настоящим путём до
    запуска: всё, что core читает и пишет дальше, — по нему."""
    real = _dir(tmp_path / "real", 0o700)
    link = tmp_path / "awg"
    link.symlink_to(real)
    for k in [k for k in os.environ if k.startswith("AWG_CORE_")]:
        monkeypatch.delenv(k)
    monkeypatch.setenv("AWG_CORE_AWG_DIR", str(link))
    seen = []

    async def run(conf):
        seen.append(conf)
    monkeypatch.setattr(core_main, "_run", run)
    assert core_main.main() == 0
    assert [c.awg_dir for c in seen] == [os.path.realpath(real)], seen


def test_process_with_an_open_awg_dir_exits_2_with_one_line(tmp_path):
    """Процесс целиком: каталог конфигов AWG пишется группой — код 2 одной
    строкой, без трассы и без каталога состояния (юнит не перезапускает core
    по кругу с негодным окружением втихую)."""
    awg = _dir(tmp_path / "awg", 0o775)
    r = subprocess.run([sys.executable, "-m", "awgbot", "core"], cwd=tmp_path, capture_output=True, text=True,
                       timeout=60, env=_env(AWG_CORE_STATE=str(tmp_path / "st"), AWG_CORE_AWG_DIR=str(awg)))
    assert r.returncode == 2, f"код {r.returncode}\n{r.stderr[-2000:]}"
    assert len(_lines(r.stderr)) == 1 and "Traceback" not in r.stderr, r.stderr[-2000:]
    assert str(awg) in r.stderr and "на запись" in r.stderr, r.stderr
    assert not (tmp_path / "st").exists(), "при недоверенном каталоге core создал каталог состояния"


# ── после сокета: отложенное, затем такт ─────────────────────────────────────
class _Steps:
    """Сборка core для `_then_tick`: `settle` пишет шаг (или падает), такт —
    подменённый `tick.run`, тоже шагом."""

    def __init__(self, monkeypatch, settle_error=None):
        self.seen = []
        self.settle_error = settle_error

        async def run(check, stop, period=tick.PERIOD_S):
            self.seen.append("tick")
            assert check == self.check, "такт сверяет не `Core.check`"
        monkeypatch.setattr(core_main.tick, "run", run)

    def settle(self):
        self.seen.append("settle")
        if self.settle_error is not None:
            raise self.settle_error

    def check(self):
        self.seen.append("check")


async def test_then_tick_settles_first_and_only_then_ticks(monkeypatch):
    steps = _Steps(monkeypatch)
    await core_main._then_tick(steps, asyncio.Event())
    assert steps.seen == ["settle", "tick"], steps.seen


@pytest.mark.parametrize("error, traceback", [
    (core_main.ApiError("failed", {"cmd": "iptables", "code": 4}), False),
    (RuntimeError("ошибка в коде уборки"), True),
], ids=["host-refusal", "code-error"])
async def test_a_failing_settle_is_logged_and_the_tick_still_runs(monkeypatch, caplog, error, traceback):
    """Отказ отложенного (уборка, генератор) такту не мешает: строка в журнал
    — отказ хоста одной строкой с именем, ошибка кода — с трассой — и такт
    идёт, он и вернёт недоделанное. Иначе сбой уборки оставил бы core без
    сверки до перезапуска."""
    steps = _Steps(monkeypatch, settle_error=error)
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        await core_main._then_tick(steps, asyncio.Event())
    assert steps.seen == ["settle", "tick"], steps.seen
    failed = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(failed) == 1, caplog.text
    assert bool(failed[0].exc_info) is traceback, caplog.text


async def test_the_socket_is_open_before_settle_starts(tmp_path, no_programs, monkeypatch):
    """Долгое (уборка сотен прежних правил, генератор перехвата до минуты) —
    после открытия сокета: бот ждёт core секунды, и пока `settle` идёт, первая
    команда уже получает ответ."""
    import threading
    built = core_main.server.build
    seen = {}
    release = threading.Event()

    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")

        def build(host, desired, **kw):
            core = built(host, desired, **kw)

            def settle():
                seen["socket"] = os.path.exists(path)
                release.wait(10)                                # долгий шаг: держит, пока тест не спросит core
            return type(core)(core.dispatcher, core.restore, core.check, core.stop, settle)
        monkeypatch.setattr(core_main.server, "build", build)
        conf = core_main.Settings(sock=path, state=tmp_path / "state", scripts=str(tmp_path) + "/",
                                  awg_dir=str(tmp_path / "awg"), **_DNS, agent_uid=os.getuid(), sock_gid=None)
        stop = asyncio.Event()
        task = asyncio.ensure_future(core_main.serve(conf, stop))
        try:
            await _until(lambda: "socket" in seen or task.done())
            assert seen.get("socket") is True, "settle начался раньше, чем открылся сокет"
            c = SyncClient(path, part="agent", via="core")
            try:
                wire, _ = await asyncio.to_thread(c.call, "fw.drop_get", {})
            finally:
                c.close()
            assert wire == {"gen": 0, "addrs": []}, "команда не получила ответа, пока идёт settle"
        finally:
            release.set()
            stop.set()
            await asyncio.wait_for(task, 10)
