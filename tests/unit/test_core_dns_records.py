"""Модуль core/dns/records: файл записей резолвера администратора — сервисы SMB
локальных сетей шлюзов для устройств администратора в туннеле (DNS-SD).

Проверяется над подставным хостом (`tests/corekit.py`: `FakeHost`): что
оказалось в файле записей и с какими правами, какие программы запущены и в
каком порядке, что принято в хранилище образов.

Цена ошибки. Резолвер администратора — единственный DNS устройств
администратора: файл, не принятый `dnsmasq --test` и оставленный на месте, —
экземпляр не поднимется после следующего рестарта, у администратора нет имён
вовсе (не только SMB). Рестарт без смены текста — сброшенный кэш и окно без DNS
у администратора на каждой сверке. Запись не по форме, пропущенная в файл, —
директива в конфиге резолвера от root (`server=` увёл бы DNS устройств
администратора). Отказ, после которого образ всё равно принят, — повтор той же
команды ничего не делает, и записи так и не доходят до резолвера. Файл,
снесённый руками и не возвращённый тактом, — Finder пуст до следующего
изменения списка.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from awgbot.common import smbdns, timeouts
from awgbot.core import server
from awgbot.core.desired import Desired
from awgbot.core.dns import api as dns_api
from awgbot.core.dns import records as R
from awgbot.core.dns.model import DIGEST, NETS, SERVICES, SmbService
from awgbot.core.dns.ops import Dns
from awgbot.core.dns.records import ADMIN_CONF, OWNER, RECORDS, RECORDS_DIR, RESOURCE, Records
from awgbot.core.os.host import Done
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import time_ms
from awgbot.proto.transport.inproc import InProc
from tests.corekit import File, FakeHost, core_over

pytestmark = pytest.mark.unit

UNIT = "awgbot-admin-dns"
TEST = ("dnsmasq", "--test", "--conf-file=" + ADMIN_CONF)
RESTART = ("systemctl", "restart", UNIT)
ACTIVE = ("systemctl", "is-active", "--quiet", UNIT)
OLD = b"# prior\nlocal=/awg.internal/\nhost-record=old.awg.internal,10.240.1.99\n"
DG = "0123456789abcdef"
NETS2 = ("10.8.1.0/24", "10.8.1.7/32")

NAS = SmbService("NASPi5", "naspi5", "10.240.1.10", 445)
BACKUP = SmbService("Backup", "backup", "10.241.68.20", 445)
TWO = (BACKUP, NAS)


def _text(services, nets=NETS2, digest=DG) -> str:
    """Текст файла так, как его соберёт общий рендер: записи в порядке
    (адрес, порт), зоны подсетей, строка владельца, отпечаток."""
    items = sorted(({"n": s.name, "h": s.host, "a": s.addr, "p": s.port} for s in services),
                   key=lambda r: (r["a"], r["p"]))
    return smbdns.render(items, smbdns.zones_of(nets), OWNER, digest)


STATE = "/var/lib/awgbot-core"                          # каталог состояния core на подставном хосте
PENDING = STATE + "/dns-records.pending"                # отметка хода постановки


class _Box:
    """Модуль над подставным хостом и своим хранилищем образов; экземпляр
    резолвера администратора на хосте стоит (его конфиг на месте)."""

    def __init__(self, root: Path, host=None, *, installed=True):
        self.root = root
        self.host = host or FakeHost()
        self.desired = Desired(root / "desired")
        self.desired.open()
        if installed:
            self.host.files[ADMIN_CONF] = File(b"listen-address=10.255.53.53\n", 0o644)
        self.records = Records(self.host, self.desired, state=Path(STATE))

    def again(self):
        """Тот же хост и хранилище после перезапуска core."""
        return _Box(self.root, self.host, installed=False)

    def file(self):
        f = self.host.files.get(RECORDS)
        return None if f is None else f.data

    def held(self):
        img = self.desired.get(RESOURCE)
        return None if img is None else (img.gen, img.body)

    def mark(self):
        return len(self.host.events)

    def since(self, n):
        return self.host.events[n:]

    def runs(self, n=0):
        return [e.argv for e in self.since(n) if e.kind == "run"]


@pytest.fixture
def box(tmp_path):
    return _Box(tmp_path)


# ── постановка ───────────────────────────────────────────────────────────────
def test_first_put_writes_the_file_checks_it_restarts_and_asks_if_alive(box):
    """Первый раз: каталог записей, файл 0644 (экземпляр читает его после
    сброса прав), проверка конфига экземпляра резолвером, рестарт и вопрос
    «поднялся ли» — ровно эти шаги в этом порядке."""
    assert box.records.put(TWO, NETS2, DG) is True
    steps = [(e.kind, e.path or e.argv) for e in box.host.events if e.path != PENDING]   # отметка хода — своим тестом
    assert steps == [("mkdir", RECORDS_DIR), ("write", RECORDS), ("run", TEST), ("run", RESTART),
                     ("run", ACTIVE)], steps
    assert box.host.files[RECORDS].mode == 0o644, oct(box.host.files[RECORDS].mode)
    assert box.held()[0] == 1, box.held()


def test_the_file_is_the_common_render_with_the_owner_and_the_digest(box):
    """Текст — общий рендер (`common/smbdns`): строка владельца сервера AWG,
    отпечаток источника, зоны подсетей обзора, записи в порядке (адрес, порт)."""
    box.records.put(TWO, NETS2, DG)
    text = box.file().decode()
    assert text == _text(TWO), text
    assert text.splitlines()[:2] == [OWNER, f"# hash={DG}"], text
    hosts = [ln for ln in text.splitlines() if ln.startswith("host-record=")]
    assert hosts == ["host-record=naspi5.awg.internal,10.240.1.10",
                     "host-record=backup.awg.internal,10.241.68.20"], "записи не в порядке адресов"
    assert "ptr-record=b._dns-sd._udp.7.1.8.10.in-addr.arpa,awg.internal" in text, \
        "нет зоны адреса устройства администратора — Mac с /32 не найдёт домен обзора"


def test_a_repeat_touches_nothing(box):
    """Тот же образ — ни записи, ни проверки, ни рестарта (рестарт роняет кэш
    имён у администратора); после перезапуска core — так же."""
    box.records.put(TWO, NETS2, DG)
    n = box.mark()
    assert box.records.put(TWO, NETS2, DG) is False
    assert box.since(n) == [], box.since(n)
    assert box.again().records.put(TWO, NETS2, DG) is False and box.since(n) == [], \
        "после перезапуска core тот же образ тронул хост"


def test_the_same_records_in_another_order_are_the_same_image(box):
    """Порядок записей задаёт сверка у вызывающего и может меняться от такта к
    такту: те же записи в другом порядке — не новый образ и не рестарт."""
    box.records.put((NAS, BACKUP), NETS2, DG)
    n = box.mark()
    assert box.records.put((BACKUP, NAS), NETS2, DG) is False
    assert box.since(n) == [], box.since(n)


@pytest.mark.parametrize("change", ["record", "nets", "digest"])
def test_a_change_is_a_new_generation_with_one_restart(box, change):
    box.records.put(TWO, NETS2, DG)
    n = box.mark()
    args = {"record": ((*TWO, SmbService("Media", "media", "10.240.1.11", 445)), NETS2, DG),
            "nets": (TWO, ("10.8.1.0/24",), DG),
            "digest": (TWO, NETS2, "fedcba9876543210")}[change]
    assert box.records.put(*args) is True
    assert box.file() == _text(*args).encode(), box.file()
    assert box.runs(n) == [TEST, RESTART, ACTIVE], box.runs(n)
    assert box.held()[0] == 2


@pytest.mark.parametrize("edit", [b"# manual\nserver=/awg.internal/203.0.113.66\n", None],
                         ids=["edited", "removed"])
def test_a_repeat_brings_a_hand_edited_file_back_and_answers_false(box, edit):
    """Образ тот же, а файл правили руками или сняли: команда приводит файл
    (проверка и рестарт), ответ — `False`: записи не менялись."""
    box.records.put(TWO, NETS2, DG)
    if edit is None:
        del box.host.files[RECORDS]
    else:
        box.host.files[RECORDS] = File(edit, 0o644)
    n = box.mark()
    assert box.records.put(TWO, NETS2, DG) is False
    assert box.file() == _text(TWO).encode(), "файл не приведён к принятому"
    assert box.runs(n) == [TEST, RESTART, ACTIVE], box.runs(n)
    assert box.held()[0] == 1


def test_a_file_already_in_place_is_taken_without_a_restart(box):
    """Файл на диске уже тот, что собрался бы (прежняя жизнь положила его и сама
    перезапустила резолвер — первая постановка после обновления), отметки
    оборванной постановки нет: образ принят, резолвер не перезапускается."""
    box.host.files[RECORDS] = File(_text(TWO).encode(), 0o644)
    assert box.records.put(TWO, NETS2, DG) is True
    assert box.runs() == [], box.runs()
    assert box.held()[0] == 1 and PENDING not in box.host.files


def test_a_first_put_cut_off_before_the_restart_is_finished_by_its_repeat(box):
    """Первая постановка оборвалась между записью файла и рестартом (core упал):
    образа нет, файл уже новый. Повтор той же команды обязан перезапустить
    экземпляр — иначе он работал бы без записей до своего следующего рестарта,
    а образ считался бы принятым. Дальше — как обычно: тот же образ, ничего."""
    def dies(argv, stdin):
        raise KeyboardInterrupt
    box.host.on(RESTART, dies)
    with pytest.raises(KeyboardInterrupt):
        box.records.put(TWO, NETS2, DG)
    assert box.file() == _text(TWO).encode() and box.held() is None, "сцена не та: файл или образ"
    assert PENDING in box.host.files, "оборванная постановка не оставила отметку"
    after = box.again()
    after.host.on(RESTART, Done(0, "", ""))
    n = after.mark()
    assert after.records.put(TWO, NETS2, DG) is True
    assert after.runs(n) == [RESTART, ACTIVE], after.runs(n)
    assert PENDING not in after.host.files, "отметка осталась после доведённой постановки"
    n = after.mark()
    assert after.records.put(TWO, NETS2, DG) is False and after.since(n) == []


def test_the_mark_stands_from_before_the_file_until_after_the_restart(box):
    """Отметка хода ставится раньше файла и снимается после рестарта: обрыв в
    любой точке между ними виден повтору."""
    seen = {}

    def at_test(argv, stdin):
        seen["test"] = PENDING in box.host.files
        return Done(0, "", "")

    def at_restart(argv, stdin):
        seen["restart"] = PENDING in box.host.files
        return Done(0, "", "")
    box.host.on(TEST, at_test)
    box.host.on(RESTART, at_restart)
    assert box.records.put(TWO, NETS2, DG) is True
    assert seen == {"test": True, "restart": True}, seen
    assert PENDING not in box.host.files
    writes = [e.path for e in box.host.events if e.kind == "write"]
    assert writes.index(PENDING) < writes.index(RECORDS), writes


def test_the_tick_finishes_a_put_cut_off_after_the_image_file_matched(box):
    """Отметка стоит, а файл совпадает с принятым (оборвали повторную постановку
    того же текста после записи): такт перезапускает экземпляр и снимает отметку."""
    assert box.records.put(TWO, NETS2, DG) is True
    box.host.files[PENDING] = File(b"1\n", 0o600)
    n = box.mark()
    box.records.check()
    assert box.runs(n) == [RESTART, ACTIVE], box.runs(n)
    assert PENDING not in box.host.files
    n = box.mark()
    box.records.check()
    assert box.runs(n) == [], "такт без отметки перезапустил резолвер"


def test_a_restart_refused_on_a_file_already_in_place_leaves_no_image(box):
    """Рестарт при совпавшем файле и стоящей отметке не удался — отказ, образ не
    принят, отметка остаётся: команда повторится и перезапустит снова."""
    box.host.files[RECORDS] = File(_text(TWO).encode(), 0o644)
    box.host.files[PENDING] = File(b"1\n", 0o600)
    box.host.on(RESTART, Done(1, "", "Job for awgbot-admin-dns.service failed"))
    with pytest.raises(ApiError) as ei:
        box.records.put(TWO, NETS2, DG)
    assert (ei.value.name, ei.value.data.get("why")) == ("failed", "restart"), ei.value
    assert box.held() is None and box.file() == _text(TWO).encode() and PENDING in box.host.files


# ── пустые записи ────────────────────────────────────────────────────────────
def test_empty_records_take_the_file_down_with_check_and_restart(box):
    """Записей нет — файл снимается (а не пишется пустым), экземпляр
    перезапускается: иначе он отдавал бы снятые имена до своего рестарта."""
    box.records.put(TWO, NETS2, DG)
    n = box.mark()
    assert box.records.put((), (), "") is True
    assert box.file() is None, "записи сняты, а файл на месте"
    steps = [(e.kind, e.path or e.argv) for e in box.since(n) if e.path != PENDING]
    assert steps == [("remove", RECORDS), ("run", TEST), ("run", RESTART), ("run", ACTIVE)], steps


def test_empty_again_does_nothing(box):
    box.records.put(TWO, NETS2, DG)
    box.records.put((), (), "")
    n = box.mark()
    assert box.records.put((), (), "") is False
    assert box.since(n) == [], box.since(n)


def test_empty_records_with_no_file_never_touch_the_resolver(box):
    """Первая команда «пусто» на хосте без файла — ни удаления, ни рестарта:
    перезапуск ради ничего — окно без DNS у администратора."""
    box.records.put((), (), "")
    assert box.host.events == [], box.host.events


# ── экземпляра нет ───────────────────────────────────────────────────────────
def test_without_the_admin_resolver_on_the_host_put_is_unavailable_and_writes_nothing(tmp_path):
    """Конфига экземпляра нет (резолвер администратора не ставили или сняли) —
    `unavailable{why: admin_dns}`: файл в каталог, который никто не читает, и
    рестарт несуществующей службы — не «поставлено»."""
    b = _Box(tmp_path, installed=False)
    for services in (TWO, ()):
        with pytest.raises(ApiError) as ei:
            b.records.put(services, NETS2, DG if services else "")
        assert (ei.value.name, ei.value.data) == ("unavailable", {"why": "admin_dns"}), ei.value
    assert b.host.events == [] and b.file() is None and b.held() is None


def test_dns_without_records_is_unavailable(tmp_path):
    """Модуль dns собран без файла записей — тот же отказ словами, а не
    исключение атрибута."""
    with pytest.raises(ApiError) as ei:
        Dns(FakeHost(), None).records_put(TWO, NETS2, DG)
    assert (ei.value.name, ei.value.data) == ("unavailable", {"why": "admin_dns"}), ei.value


# ── форма ────────────────────────────────────────────────────────────────────
BAD = [
    pytest.param((SmbService("NA  S", "nas", "10.240.1.10", 445),), DG, ("services", "shape"), id="name-double-space"),
    pytest.param((SmbService(" NAS", "nas", "10.240.1.10", 445),), DG, ("services", "shape"), id="name-leading-space"),
    pytest.param((SmbService("NAS ", "nas", "10.240.1.10", 445),), DG, ("services", "shape"), id="name-trailing-space"),
    pytest.param((SmbService("N" * 64, "nas", "10.240.1.10", 445),), DG, ("services", "shape"), id="name-64"),
    pytest.param((SmbService('x",\nserver=/awg.internal/203.0.113.66\n#', "nas", "10.240.1.10", 445),), DG,
                 ("services", "shape"), id="name-directive"),
    pytest.param((SmbService("NAS", "Nas", "10.240.1.10", 445),), DG, ("services", "shape"), id="host-upper"),
    pytest.param((SmbService("NAS", "nas.local", "10.240.1.10", 445),), DG, ("services", "shape"), id="host-dot"),
    pytest.param((SmbService("NAS", "nas", "10.240.1.10", 0),), DG, ("services", "shape"), id="port-0"),
    pytest.param((SmbService("NAS", "nas", "10.240.1.10", 445), SmbService("Other", "other", "10.240.1.10", 445)),
                 DG, ("services", "duplicate"), id="same-addr-port"),
    pytest.param(TWO, "0123456789ABCDEF", ("digest", "shape"), id="digest-upper"),
    pytest.param(TWO, "zz", ("digest", "shape"), id="digest-not-hex"),
    pytest.param(TWO, "ab\n", ("digest", "shape"), id="digest-newline"),
]


@pytest.mark.parametrize("services,digest,where", BAD)
def test_records_out_of_shape_are_invalid_and_touch_neither_the_host_nor_the_image(box, services, digest, where):
    """Запись не по форме — `invalid` с полем и причиной, до хоста: прежний
    файл байт в байт, ни проверки, ни рестарта, образ не тронут. Отпечаток —
    строка комментария в файле: перевод строки в нём — чужая директива."""
    box.host.files[RECORDS] = File(OLD, 0o644)
    with pytest.raises(ApiError) as ei:
        box.records.put(services, NETS2, digest)
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": where[0], "why": where[1]}), ei.value
    assert box.host.events == [] and box.file() == OLD and box.held() is None


def test_two_services_on_one_address_with_other_ports_are_two_records(box):
    """Дубль — это тот же адрес и тот же порт; SMB и Time Machine одного NAS
    на разных портах — две записи."""
    tm = SmbService("Time Machine", "naspi5", "10.240.1.10", 10445)
    assert box.records.put((NAS, tm), NETS2, DG) is True
    assert box.file().decode().count("srv-host=") == 2, box.file()


# ── отказ проверки: прежний файл, без рестарта, образ не принят ──────────────
def _refuse_test(host):
    host.on(("dnsmasq", "--test"), Done(1, "", "dnsmasq: bad option at line 3 of awg-smb.conf"))


def test_a_refused_check_puts_the_old_file_back_and_does_not_restart(box):
    """Резолвер не принял конфиг: прежний файл байт в байт (иначе экземпляр,
    перезапущенный кем угодно, не поднялся бы), рестарта не было, отказ
    `failed` с хвостом вывода, образ не принят."""
    box.host.files[RECORDS] = File(OLD, 0o644)
    _refuse_test(box.host)
    with pytest.raises(ApiError) as ei:
        box.records.put(TWO, NETS2, DG)
    assert ei.value.name == "failed", ei.value
    assert {k: ei.value.data[k] for k in ("cmd", "why", "code")} == {"cmd": "dnsmasq", "why": "test", "code": 1}
    assert "bad option" in ei.value.data["tail"], ei.value.data
    assert box.file() == OLD, "после отказа проверки файл не прежний"
    assert RESTART not in box.runs(), box.runs()
    assert box.held() is None, "образ принят, хотя резолвер его не принял"


def test_a_refused_check_without_a_previous_file_leaves_no_file(box):
    _refuse_test(box.host)
    with pytest.raises(ApiError):
        box.records.put(TWO, NETS2, DG)
    assert box.file() is None, "новый файл остался после отказа проверки"
    assert [e.kind for e in box.host.events if e.path != PENDING] == ["mkdir", "write", "run", "remove"], box.host.events
    assert PENDING not in box.host.files, "отказ проверки с возвращённым прежним оставил отметку"


def test_after_a_refused_check_the_same_command_tries_again(box):
    """Повтор той же команды пишет и проверяет заново — и проходит, когда
    резолвер стал принимать: образ после отказа не принят."""
    _refuse_test(box.host)
    for _ in range(2):
        n = box.mark()
        with pytest.raises(ApiError):
            box.records.put(TWO, NETS2, DG)
        assert box.runs(n) == [TEST], "повтор не проверял конфиг заново"
    box.host.on(("dnsmasq", "--test"), Done(0, "dnsmasq: syntax check OK.", ""))
    n = box.mark()
    assert box.records.put(TWO, NETS2, DG) is True
    assert box.runs(n) == [TEST, RESTART, ACTIVE] and box.file() == _text(TWO).encode()


def test_a_refused_check_on_taking_records_down_puts_the_file_back(box):
    """Снятие записей тоже проверяется: не принял — файл возвращён, образ
    прежний (повтор снятия попробует снова)."""
    box.records.put(TWO, NETS2, DG)
    _refuse_test(box.host)
    with pytest.raises(ApiError) as ei:
        box.records.put((), (), "")
    assert ei.value.data.get("why") == "test", ei.value
    assert box.file() == _text(TWO).encode(), "снятый файл не возвращён после отказа проверки"
    assert box.held()[0] == 1


@pytest.mark.parametrize("failure", [
    ApiError("unavailable", {"cmd": "dnsmasq"}),
    ApiError("failed", {"cmd": "dnsmasq", "why": "timeout", "tail": ""}),
], ids=["no-program", "timeout"])
def test_a_check_that_could_not_run_keeps_the_old_file(box, failure):
    """Резолвера на хосте нет или проверка не уложилась: отказ как есть,
    прежний файл на месте, рестарта нет, образ не принят."""
    box.host.files[RECORDS] = File(OLD, 0o644)
    box.host.on(("dnsmasq",), failure)
    with pytest.raises(ApiError) as ei:
        box.records.put(TWO, NETS2, DG)
    assert ei.value is failure, ei.value
    assert box.file() == OLD and RESTART not in box.runs() and box.held() is None


# ── отказ рестарта: прежний файл и ещё один рестарт на нём ───────────────────
def test_a_failed_restart_puts_the_old_file_back_and_restarts_on_it(box):
    """Экземпляр с новым файлом не поднялся и, скорее всего, лежит: прежний
    файл — и второй рестарт уже на нём. Без второго рестарта у администратора
    не было бы DNS до следующей команды."""
    box.host.files[RECORDS] = File(OLD, 0o644)
    seen = []

    def restart(argv, stdin):
        seen.append(box.file())
        return Done(1, "", "Job for awgbot-admin-dns.service failed") if len(seen) == 1 else Done(0, "", "")
    box.host.on(RESTART, restart)
    with pytest.raises(ApiError) as ei:
        box.records.put(TWO, NETS2, DG)
    assert ei.value.name == "failed", ei.value
    assert {k: ei.value.data[k] for k in ("cmd", "why", "code")} == {"cmd": "systemctl", "why": "restart",
                                                                      "code": 1}
    assert "Job for" in ei.value.data["tail"], ei.value.data
    assert box.runs() == [TEST, RESTART, RESTART, ACTIVE], box.runs()
    assert seen == [_text(TWO).encode(), OLD], "второй рестарт шёл не на прежнем файле"
    assert box.file() == OLD and box.held() is None


def test_a_failed_restart_without_a_previous_file_removes_the_new_one(box):
    box.host.on(RESTART, Done(1, "", "failed"))
    with pytest.raises(ApiError):
        box.records.put(TWO, NETS2, DG)
    assert box.file() is None and box.runs() == [TEST, RESTART, RESTART], box.runs()


def test_an_instance_inactive_after_the_restart_is_failed_inactive(box, caplog):
    """Рестарт прошёл, а экземпляр не активен (упал сразу на новом файле) —
    тоже отказ: прежний файл, ещё один рестарт на нём, образ не принят. Второй
    сбой — строкой в журнал, а не вместо первого отказа."""
    box.host.files[RECORDS] = File(OLD, 0o644)
    box.host.on(ACTIVE, Done(3, "", ""))
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        with pytest.raises(ApiError) as ei:
            box.records.put(TWO, NETS2, DG)
    assert (ei.value.name, ei.value.data.get("cmd"), ei.value.data.get("why")) == \
        ("failed", "systemctl", "inactive"), ei.value
    assert box.runs() == [TEST, RESTART, ACTIVE, RESTART, ACTIVE], box.runs()
    assert box.file() == OLD and box.held() is None
    assert any("не перезапущен" in r.getMessage() for r in caplog.records), caplog.text


def test_after_a_failed_restart_the_same_command_passes_once_fixed(box):
    box.host.on(RESTART, Done(1, "", "failed"))
    with pytest.raises(ApiError):
        box.records.put(TWO, NETS2, DG)
    box.host.on(RESTART, Done(0, "", ""))
    n = box.mark()
    assert box.records.put(TWO, NETS2, DG) is True, "после починки та же команда не прошла"
    assert box.runs(n) == [TEST, RESTART, ACTIVE] and box.file() == _text(TWO).encode()


def test_no_systemctl_still_puts_the_old_file_back(box, caplog):
    box.host.files[RECORDS] = File(OLD, 0o644)
    box.host.on(("systemctl",), ApiError("unavailable", {"cmd": "systemctl"}))
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        with pytest.raises(ApiError) as ei:
            box.records.put(TWO, NETS2, DG)
    assert ei.value.name == "unavailable", ei.value
    assert box.file() == OLD and box.held() is None
    assert any("не перезапущен" in r.getMessage() for r in caplog.records), caplog.text


# ── сроки ────────────────────────────────────────────────────────────────────
def test_steps_are_run_with_their_timeouts(box):
    box.records.put(TWO, NETS2, DG)
    assert [e.timeout for e in box.host.events if e.kind == "run"] == [R.TEST_S, R.RESTART_S, R.ACTIVE_S]


def test_records_put_is_a_script_class_operation():
    assert time_ms(dns_api.Api.records_put) == timeouts.CLASS_MS["script"]


def test_the_longest_failure_path_fits_in_the_script_class(box):
    """Самый длинный путь отказа — проверка, рестарт, «не активен», рестарт на
    прежнем файле и снова «не активен» — укладывается в потолок класса
    `script`: иначе отказ не успел бы уйти ответом, а вызывающий счёл бы core
    зависшим, пока тот ещё возвращает прежний файл."""
    box.host.on(ACTIVE, Done(3, "", ""))
    with pytest.raises(ApiError):
        box.records.put(TWO, NETS2, DG)
    spent = sum(e.timeout for e in box.host.events if e.kind == "run")
    assert len(box.runs()) == 5, box.runs()
    assert spent < timeouts.CLASS_MS["script"] / 1000, \
        f"сроки шагов в сумме {spent} с при потолке класса {timeouts.CLASS_MS['script'] / 1000} с"


# ── такт: Records.check ──────────────────────────────────────────────────────
def test_check_without_an_image_does_nothing(box):
    box.records.check()
    assert box.host.events == [] and box.file() is None


@pytest.mark.parametrize("edit", [b"# manual\n", None], ids=["edited", "removed"])
def test_check_brings_back_a_diverged_file_with_check_and_restart(box, edit, caplog):
    box.records.put(TWO, NETS2, DG)
    if edit is None:
        del box.host.files[RECORDS]
    else:
        box.host.files[RECORDS] = File(edit, 0o644)
    n = box.mark()
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        box.records.check()
    assert box.file() == _text(TWO).encode(), "такт не вернул файл записей"
    assert box.runs(n) == [TEST, RESTART, ACTIVE], box.runs(n)
    assert any("разошёлся" in r.getMessage() for r in caplog.records), caplog.text


def test_check_brings_back_a_file_that_was_left_after_records_were_taken_down(box):
    """Записи сняты, а файл вернули руками (или из резервной копии) — такт
    снимает его: принятое «пусто» — тоже образ."""
    box.records.put(TWO, NETS2, DG)
    box.records.put((), (), "")
    box.host.files[RECORDS] = File(OLD, 0o644)
    box.records.check()
    assert box.file() is None, "такт оставил файл при принятом «записей нет»"


def test_check_with_the_file_in_place_runs_nothing(box):
    """Файл совпадает с принятым — ни одного запуска: такт идёт раз в минуту,
    и рестарт на каждом ронял бы кэш имён у администратора."""
    box.records.put(TWO, NETS2, DG)
    n = box.mark()
    for _ in range(3):
        box.records.check()
    assert box.since(n) == [], box.since(n)


def test_check_without_the_admin_resolver_stays_quiet(box, caplog):
    """Резолвер администратора сняли (`awg-bot resolver admin remove`) — такт
    файл не возвращает и экземпляр не перезапускает: службы нет."""
    box.records.put(TWO, NETS2, DG)
    del box.host.files[ADMIN_CONF]
    del box.host.files[RECORDS]
    n = box.mark()
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        box.records.check()
    assert box.since(n) == [] and box.file() is None
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING], caplog.text


def test_check_with_an_image_out_of_shape_leaves_the_file_and_logs(box, caplog):
    """Принятый образ на диске правили (запись с директивой в имени): такт
    файл не трогает и пишет строку в журнал — образ с диска в конфиг от root не
    идёт."""
    box.records.put(TWO, NETS2, DG)
    path = box.root / "desired" / f"{RESOURCE}.json"
    path.write_text(json.dumps({"gen": 1, "body": {
        "items": [{"n": "x\nserver=/awg.internal/203.0.113.66", "h": "nas", "a": "10.240.1.10", "p": 445}],
        "nets": [], "digest": DG}}))
    box.host.files[RECORDS] = File(b"# manual\n", 0o644)
    n = box.mark()
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        box.records.check()
    assert box.since(n) == [] and box.file() == b"# manual\n"
    assert any(r.levelno >= logging.ERROR and "не по форме" in r.getMessage() for r in caplog.records), caplog.text


def test_check_that_could_not_bring_the_file_back_logs_and_does_not_raise(box, caplog):
    """Такт не поднимает исключение из-за отказа резолвера — остальные
    ресурсы core в том же такте сверяются; отказ — строкой в журнал."""
    box.records.put(TWO, NETS2, DG)
    del box.host.files[RECORDS]
    _refuse_test(box.host)
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        box.records.check()
    assert box.file() is None
    assert any("не возвращён" in r.getMessage() for r in caplog.records), caplog.text


# ── сквозь провод ────────────────────────────────────────────────────────────
def _stub(built):
    ip = InProc(built.dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    return remote(dns_api.Api, "dns", ip), ip


def _host():
    host = FakeHost()
    host.files[ADMIN_CONF] = File(b"listen-address=10.255.53.53\n", 0o644)
    return host


def test_records_put_over_the_wire_reaches_the_file(tmp_path):
    host = _host()
    api, _ = _stub(core_over(host, str(tmp_path / "desired")))
    assert api.records_put(TWO, NETS2, DG) is True
    assert host.files[RECORDS].data == _text(TWO).encode()
    assert api.records_put(TWO, NETS2, DG) is False
    assert host.commands().count(RESTART) == 1, host.commands()


def test_a_record_out_of_shape_is_refused_over_the_wire_and_no_file_appears(tmp_path):
    host = _host()
    api, _ = _stub(core_over(host, str(tmp_path / "desired")))
    with pytest.raises(RemoteError) as ei:
        api.records_put((SmbService("NAS", "Nas", "10.240.1.10", 445),), NETS2, DG)
    assert (ei.value.name, ei.value.data.get("path"), ei.value.data.get("why")) == \
        ("invalid", "services", "shape"), ei.value
    assert host.events == [] and RECORDS not in host.files


def test_without_the_admin_resolver_the_wire_says_unavailable_admin_dns(tmp_path):
    host = FakeHost()
    api, _ = _stub(core_over(host, str(tmp_path / "desired")))
    with pytest.raises(RemoteError) as ei:
        api.records_put(TWO, NETS2, DG)
    assert (ei.value.name, ei.value.data.get("why")) == ("unavailable", "admin_dns"), ei.value
    assert host.events == []


def _wire(services, nets, digest):
    return {"services": [{"name": s.name, "host": s.host, "addr": s.addr, "port": s.port} for s in services],
            "nets": list(nets), "digest": digest}


OVER = [
    pytest.param(tuple(SmbService(f"S{i}", f"s{i}", f"10.240.{i // 200}.{i % 200 + 1}", 445)
                       for i in range(SERVICES + 1)), NETS2, DG, "$.services", id="services-65"),
    pytest.param(TWO, tuple(f"10.8.{i}.0/24" for i in range(NETS + 1)), DG, "$.nets", id="nets-65"),
    pytest.param(TWO, NETS2, "a" * (DIGEST + 1), "$.digest", id="digest-17"),
]


@pytest.mark.parametrize("services,nets,digest,path", OVER)
def test_more_than_the_contract_allows_is_refused_by_the_codec(tmp_path, services, nets, digest, path):
    """Сверх пределов договора (записи, подсети, знаки отпечатка) — отказ
    кодека: заглушка клиента такой вызов не отправляет, а core, получив его в
    обход заглушки, отвечает `invalid` до модуля. Хост не тронут."""
    host = _host()
    api, ip = _stub(core_over(host, str(tmp_path / "desired")))
    with pytest.raises(ValueError, match="above_max"):
        api.records_put(services, nets, digest)
    with pytest.raises(RemoteError) as ei:
        ip.call("dns.records_put", _wire(services, nets, digest))
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "above_max"), ei.value
    assert path in str(ei.value.data.get("path")), ei.value.data
    assert host.events == [] and RECORDS not in host.files


def test_exactly_the_contract_limits_are_taken(tmp_path):
    """Ровно предел — принимается: 64 записи (столько держит получатель),
    64 подсети, отпечаток в 16 знаков."""
    host = _host()
    api, _ = _stub(core_over(host, str(tmp_path / "desired")))
    services = tuple(SmbService(f"S{i}", f"s{i}", f"10.240.{i // 200}.{i % 200 + 1}", 445) for i in range(SERVICES))
    nets = tuple(f"10.8.{i}.0/24" for i in range(NETS))
    assert api.records_put(services, nets, "f" * DIGEST) is True
    assert host.files[RECORDS].data.decode().count("srv-host=") == SERVICES


def test_the_build_hands_records_to_dns_and_the_tick_checks_them(tmp_path):
    """Сборка core отдаёт модулю dns файл записей, и такт core возвращает
    разошедшийся файл — без отдельного вызова снаружи."""
    host = _host()
    desired = Desired(tmp_path / "desired")
    desired.open()
    built = server.build(host, desired)
    api, _ = _stub(built)
    api.records_put(TWO, NETS2, DG)
    host.files[RECORDS] = File(b"# manual\n", 0o644)
    built.check()
    assert host.files[RECORDS].data == _text(TWO).encode(), "такт core не вернул файл записей"
