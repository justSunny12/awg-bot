"""Гостевой экземпляр не от root — сторона бота резерва и самого гостя.

- файл гостю при живом госте (`rsvzone.guest_put` → `rsvput.put`) уходит в службу
  хоста (`zone.guest_put`) дескриптором; отказ службы хоста — `OSError` (его и
  ловили вызывающие при записи файла); прямой записи бота резерва по путям
  гостя (`write_private` с путём `rep.bin`, `tg_take`, `tg_pool.json`) нет;
- данные из каталогов гостя бот резерва читает без следования ссылке, только
  обычный файл и в пределе: подложенная ссылка или канал не читаются и не вешают;
- локальный канал: сокет открыт группе гостя (0660), чужой пользователь — отказ
  и строка в журнал, а сессия гостя не вытесняется; гость к сокету не от root
  не подключается;
- отметка перезапуска резолвера зоны — в каталоге состояния зоны; гость ждёт
  новую, прежняя с тем же текстом не в счёт;
- срез конфига клона кодом — тот же текст, что печатал `awg-quick strip`.

Цена ошибки: бот резерва от root, пишущий по ссылке гостя, — запись в любой
файл хоста; читающий по ней — чужой файл в его памяти или вечное ожидание
писателя канала; чужой процесс на канале — команды гостю от имени резерва.
"""
from __future__ import annotations

import ast
import asyncio
import logging
import os
import stat
import tempfile
import types

import pytest

from awgbot.common import config
from awgbot.core.zone import ops as Z
from awgbot.infra import rsvput, rsvzone
from awgbot.infra.awg.quickstrip import strip_quick
from awgbot.infra.routing import feeds
from awgbot.runtime.pairlink import guestctl, guestsock
from tests.archkit import ROOT
from tests.zonekit import ZoneRuns

pytestmark = pytest.mark.unit


# ── файл гостю — службой хоста ──────────────────────────────────────────────

def test_a_file_for_the_guest_goes_to_the_host_service_by_descriptor(core_inproc):
    rsvput.put("tg_pool.json", '{"pool": []}')
    assert "zone.guest_put" in core_inproc.calls
    [ev] = [e for e in core_inproc.host.events if e.kind == "place"]
    assert ev.path == f"{Z.RUN_DIR}/tg_pool.json" and ev.data == b'{"pool": []}' and ev.mode == 0o644
    assert ev.owner == (os.getuid(), os.getgid())


def test_a_refusal_of_the_host_service_is_an_os_error_for_the_callers(core_inproc):
    core_inproc.host.links[Z.RUN_DIR] = "/etc"
    with pytest.raises(OSError):
        rsvput.put("tg_take", "1")


def test_the_guest_itself_does_not_ask_the_host_service(core_inproc, monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)
    with pytest.raises(OSError):
        rsvput.put("tg_take", "1")
    assert "zone.guest_put" not in core_inproc.calls


GUEST_FILES = ("REP_PATH", "TG_TAKE_FILE", "TG_POOL_FILE")
# сам гость пишет свой снимок реплики в своё хранилище — он не root
GUEST_OWN = {"awgbot/agent/reserve/guest/guest.py"}


def test_no_reserve_module_writes_a_guest_file_by_its_path():
    offenders = []
    for p in sorted((ROOT / "awgbot").rglob("*.py")):
        rel = p.relative_to(ROOT).as_posix()
        if rel in GUEST_OWN:
            continue
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and node.func.attr in ("write_private", "write_private_with") and node.args:
                arg = ast.unparse(node.args[0])
                if any(name in arg for name in GUEST_FILES):
                    offenders.append(f"{rel}:{node.lineno} {arg}")
    assert not offenders, offenders


# ── чтение из каталогов гостя ───────────────────────────────────────────────

def test_a_link_in_place_of_the_replica_is_not_read(tmp_path):
    (tmp_path / "secret").write_bytes(b"host")
    (tmp_path / "rep.bin").symlink_to(tmp_path / "secret")
    with pytest.raises(OSError):
        rsvzone.guest_read(tmp_path / "rep.bin")
    assert rsvzone.rep_sizes(tmp_path / "rep.bin") == (0, 0)


def test_a_pipe_in_place_of_a_file_is_refused_without_waiting_for_a_writer(tmp_path):
    os.mkfifo(tmp_path / "webhook.json")
    assert rsvzone.guest_json(tmp_path / "webhook.json") == {}
    with pytest.raises(OSError):
        rsvzone.guest_read(tmp_path / "webhook.json")


def test_a_file_over_the_limit_is_refused_and_a_plain_one_is_read(tmp_path):
    (tmp_path / "rep.bin").write_bytes(b"x" * 16)
    assert rsvzone.guest_read(tmp_path / "rep.bin", 16) == b"x" * 16
    with pytest.raises(OSError):
        rsvzone.guest_read(tmp_path / "rep.bin", 15)
    (tmp_path / "webhook.json").write_text('{"port": 8443}', encoding="utf-8")
    assert rsvzone.guest_json(tmp_path / "webhook.json") == {"port": 8443}


# ── локальный канал гостя ───────────────────────────────────────────────────

def _sock_dir():
    return tempfile.mkdtemp(prefix="rg", dir="/tmp")             # путь сокета короче 104 символов


async def test_the_socket_is_open_to_the_guest_group_only():
    d = _sock_dir()
    srv = guestctl.GuestCtlServer(types.SimpleNamespace(), os.path.join(d, "g.sock"))
    await srv.ensure()
    try:
        st = os.lstat(srv.path)
        assert stat.S_IMODE(st.st_mode) == 0o660 and st.st_gid == os.getgid()
    finally:
        await srv.stop()


async def test_without_the_guest_user_the_socket_stays_private_until_it_appears(monkeypatch):
    monkeypatch.setattr(rsvzone, "guest_ids", lambda: None)
    d = _sock_dir()
    srv = guestctl.GuestCtlServer(types.SimpleNamespace(), os.path.join(d, "g.sock"))
    await srv.ensure()
    try:
        assert stat.S_IMODE(os.lstat(srv.path).st_mode) == 0o600
        monkeypatch.setattr(rsvzone, "guest_ids", lambda: (os.getuid(), os.getgid()))
        await srv.ensure()
        assert stat.S_IMODE(os.lstat(srv.path).st_mode) == 0o660
    finally:
        await srv.stop()


async def test_a_foreign_user_is_refused_logged_and_does_not_push_out_the_guest(monkeypatch, caplog):
    d = _sock_dir()
    srv = guestctl.GuestCtlServer(types.SimpleNamespace(), os.path.join(d, "g.sock"))
    await srv.ensure()
    try:
        guest = object()
        srv._writer = guest                                      # сессия гостя уже есть
        monkeypatch.setattr(rsvzone, "guest_ids", lambda: (os.getuid() + 1, os.getgid()))
        caplog.set_level(logging.WARNING, logger=guestsock.log.name)
        reader, writer = await asyncio.open_unix_connection(srv.path)
        assert await asyncio.wait_for(reader.read(), 5) == b"", "чужому соединение не закрыто"
        writer.close()
        assert srv._writer is guest
        assert [r for r in caplog.records if r.name == guestsock.log.name and str(os.getuid()) in r.getMessage()]
    finally:
        srv._writer = None
        await srv.stop()


def test_the_guest_connects_only_to_a_socket_of_root(tmp_path, monkeypatch):
    path = tmp_path / "g.sock"
    path.write_text("", encoding="utf-8")
    assert guestsock.sock_ours(str(path))                     # в тестах «root» — сам тест (conftest)
    monkeypatch.setattr(rsvzone, "GUEST_SOCK_OWNER", os.getuid() + 1)
    assert not guestsock.sock_ours(str(path))
    assert not guestsock.sock_ours(str(tmp_path / "absent"))


# ── отметка перезапуска резолвера зоны ──────────────────────────────────────

TEXT = "nftset=/a.ru/4#inet#awg_bot_route#vpn_base\n"


def test_the_guest_waits_for_a_new_mark_in_the_zone_state_directory(tmp_path, monkeypatch):
    ZoneRuns(monkeypatch)
    state = tmp_path / "state"
    state.mkdir()
    monkeypatch.setattr(rsvzone, "STATE_DIR", state)
    mark = state / "dnsmasq-rf.applied"
    mark.write_text(TEXT, encoding="utf-8")                    # прежняя отметка с тем же текстом
    real = feeds._put_in_place

    def put(tmp, path):
        real(tmp, path)
        new = state / ".new"
        new.write_text(TEXT, encoding="utf-8")
        os.replace(new, mark)                                    # юнит — новым файлом и подменой имени
    monkeypatch.setattr(feeds, "_put_in_place", put)
    assert feeds.write_dnsmasq_conf(TEXT, str(tmp_path / "dnsmasq-rf.conf")) is True
    assert feeds.applied_path() == str(mark)


# ── срез конфига клона кодом ────────────────────────────────────────────────
# ожидания — вывод `awg-quick strip` (разбор parse_options wg-quick): строка без пробелов по
# краям, ключи awg-quick в [Interface] без учёта регистра прочь, в конце — ещё пустая строка
STRIPS = [
    ("[Interface]\nAddress = 10.8.1.1/24\nListenPort = 45877\nPrivateKey = DUMMY\nMTU = 1376\nDNS = 10.8.1.1\n"
     "Table = off\nPostUp = iptables -A x\nSaveConfig = true\n\n[Peer]\nPublicKey = DUMMY-pub\nAllowedIPs = 10.8.1.2/32\n",
     "[Interface]\nListenPort = 45877\nPrivateKey = DUMMY\n\n[Peer]\nPublicKey = DUMMY-pub\nAllowedIPs = 10.8.1.2/32\n\n"),
    ("[interface]\n  address=10.8.1.1/24  \n\tjc = 4\nprivatekey = DUMMY # ключ\n",
     "[interface]\njc = 4\nprivatekey = DUMMY # ключ\n\n"),
    ("[Interface]\nPrivateKey = DUMMY\n[Peer]\nPublicKey = DUMMY-pub\nAddress = 10.8.1.9\n# Address = x\nAllowedIPs = 10.8.1.2/32",
     "[Interface]\nPrivateKey = DUMMY\n[Peer]\nPublicKey = DUMMY-pub\nAddress = 10.8.1.9\n# Address = x\n"
     "AllowedIPs = 10.8.1.2/32\n\n"),
    ("[Interface]\nMTU\nPrivateKey = DUMMY\n\n\n", "[Interface]\nPrivateKey = DUMMY\n\n\n\n"),
]


@pytest.mark.parametrize("text, want", STRIPS, ids=["full", "case-and-spaces", "peer-keys-stay", "bare-key"])
def test_the_code_strip_gives_what_awg_quick_strip_printed(text, want):
    assert strip_quick(text) == want


def test_awg_quick_is_not_a_program_of_the_zone_any_more():
    from awgbot.infra import zonexec
    assert "awg-quick" not in zonexec.PROGRAMS
