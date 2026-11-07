"""core: таблица адресов в туннеле `inet awg_lan_map` (`core/route/lanmap.py`) —
образ «записи, пространство, префиксы слотов», постановка проверкой `nft -c`
и атомарной заменой, снятие, возврат тактом и стартом, форма образа.

Хост — подставной (`FakeHost`), ядро таблицы — `LanmapKernel` из
tests/corekit.py: список таблиц как у `nft list tables`, проверка и загрузка
текста, снятие (без таблицы — код 1, как у настоящего).

Цена ошибки:
- тот же образ перевыставляет таблицу — на каждом такте агента `nft -f`
  рвёт записи conntrack зон, соединения админа к сетям шлюзов обрываются;
- текст не проверен `nft -c` до загрузки или отказ проверки принят образом —
  такт core раз за разом ставит отвергнутое, а агент считает, что стоит;
- таблицу снесли (перезагрузка, `nft flush ruleset`) и такт её не вернул —
  адреса в туннеле открыты в никуда: guard снят, помеченное слоту уходит к
  провайдеру; после перезагрузки сети шлюзов недоступны до правки из бота;
- пустой образ трогает чужое — такт снимает таблицу, которую поставил не
  core; битый образ на диске роняет старт core целиком;
- форма не проверена — двойник вне префикса своего слота переводит адреса
  чужого слота, два линка у слота пускают его трафик в чужой линк;
- гость (резервный экземпляр в зоне) ставит таблицу в ядро хоста или зовёт
  core — перевод гостя ложится на трафик хоста.
"""
from __future__ import annotations

import json
import logging
import shutil

import pytest

from awgbot.common import timeouts
from awgbot.core.desired import Desired
from awgbot.core.os.host import Done
from awgbot.core.route import api as route_api
from awgbot.core.route.lanmap import APPLY_S, RESOURCE, Lanmap, render
from awgbot.core.route.model import LAN_ENTRIES, LAN_SLOT_MAX, LanEntry, LanPrefix
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.transport.inproc import InProc
from tests.corekit import LANMAP_CHECK, LANMAP_DROP, LANMAP_LIST, NFT_LOAD, FakeHost, LanmapKernel, core_over
from tests.unit.test_lanmap_render import GOLDEN

pytestmark = pytest.mark.unit

SPACE = "10.240.0.0/12"
PREF = (LanPrefix(1, "10.240.0.0/16"), LanPrefix(2, "10.241.0.0/16"))
TWO = (LanEntry(1, "awglink", "192.168.1.0/24", "10.240.1.0/24"),
       LanEntry(2, "awglink2", "192.168.1.0/24", "10.241.1.0/24"))
ONE = (TWO[0],)


def _nft_answers(host, answer):
    """Любая команда nft отвечает `answer` (нет программы, срок вышел)."""
    for prefix in (LANMAP_LIST, LANMAP_CHECK, NFT_LOAD, ("nft", "delete", "table")):
        host.on(prefix, answer)


class _Box:
    """Модуль над подставным хостом; `restart()` — core перезапущен: образ
    читается с диска заново, ядро — как было."""

    def __init__(self, root, *, programs=None):
        self.host = FakeHost() if programs is None else FakeHost(programs=programs)
        self.kernel = LanmapKernel(self.host)
        self.desired = Desired(root)
        self.desired.open()
        self.lm = Lanmap(self.host, self.desired)

    def restart(self):
        self.lm = Lanmap(self.host, self.desired)

    def fresh(self):
        """Журнал команд с чистого листа (что сделал следующий шаг)."""
        self.host.events.clear()

    def held(self):
        img = self.desired.get(RESOURCE)
        return None if img is None else img.body


@pytest.fixture
def box(tmp_path):
    return _Box(tmp_path / "desired")


# ── постановка ───────────────────────────────────────────────────────────────

def test_a_new_image_is_checked_then_loaded_with_the_same_text(box):
    """Сначала `nft -c` (отказ — словами nft, ядро не тронуто), потом `nft -f`
    тем же текстом: проверено одно, а загружено другое — проверка ничего не
    гарантирует."""
    assert box.lm.put(TWO, SPACE, PREF) is True
    runs = [e for e in box.host.events if e.kind == "run"]
    assert [e.argv for e in runs] == [LANMAP_CHECK, NFT_LOAD], [e.argv for e in runs]
    assert runs[0].stdin == runs[1].stdin == GOLDEN.encode("utf-8"), "проверен и загружен не тот же текст"
    assert box.kernel.text == GOLDEN
    assert sum(e.timeout for e in runs) <= timeouts.LOCAL_APPLY, "постановка не укладывается в бюджет команды"
    assert box.held() is not None, "поставленное не принято образом"


def test_the_same_image_again_touches_nothing_whatever_the_order(box):
    """Тот же образ — хост не трогается; порядок записей и префиксов — не
    состояние: агент собирает их из базы в каком придётся порядке."""
    box.lm.put(TWO, SPACE, PREF)
    box.fresh()
    assert box.lm.put(TWO, SPACE, PREF) is False
    assert box.lm.put(tuple(reversed(TWO)), SPACE, tuple(reversed(PREF))) is False
    assert box.host.commands() == [], box.host.commands()


def test_the_same_image_after_a_core_restart_touches_nothing(box):
    """Образ — на диске: перезапуск core не превращает первую же правку агента
    в перевыставление таблицы."""
    box.lm.put(TWO, SPACE, PREF)
    box.restart()
    box.fresh()
    assert box.lm.put(TWO, SPACE, PREF) is False and box.host.commands() == []


def test_a_changed_image_replaces_the_table(box):
    box.lm.put(TWO, SPACE, PREF)
    assert box.lm.put(ONE, SPACE, PREF) is True
    assert "awglink2" not in box.kernel.text and "real1" in box.kernel.text
    assert box.kernel.text == render(ONE, SPACE, {1: "10.240.0.0/16"})


def test_no_entries_take_the_table_down_and_again_do_nothing(box):
    """Подсетей не осталось — таблицы быть не должно (половина механизма без
    политики слотов); повтор пустого — ни одной команды."""
    box.lm.put(TWO, SPACE, PREF)
    box.fresh()
    assert box.lm.put((), SPACE, PREF) is True
    assert box.host.commands() == [LANMAP_DROP] and box.kernel.text is None
    box.fresh()
    assert box.lm.put((), SPACE, PREF) is False and box.host.commands() == []
    assert box.lm.put((), SPACE, ()) is False, "пустой образ с иными префиксами — всё тот же пустой"


def test_taking_down_a_table_that_is_already_gone_is_not_a_failure(box):
    """Таблицу уже снесли руками или перезагрузкой: снятие с кодом 1 — то же
    «таблицы нет», а не отказ, из-за которого агент повторял бы его вечно."""
    box.lm.put(TWO, SPACE, PREF)
    box.kernel.reboot()
    assert box.lm.put((), SPACE, PREF) is True
    assert box.held() == {"entries": [], "space": "", "prefixes": []}


def test_an_empty_put_takes_down_a_table_left_without_an_accepted_image(box):
    """Таблица стоит в ядре, а образа у core нет (поставил прежний процесс до
    перехода на core, или каталог образов потерян): подсетей больше нет — она
    снимается, а не остаётся половиной механизма до перезагрузки. Прежде это
    закрывал взгляд в ядро первой сверкой процесса; теперь сверка домена его
    не делает и рассчитывает на исполнителя (как делает исполнитель гостя)."""
    box.kernel.text = GOLDEN
    box.lm.put((), SPACE, ())
    assert box.kernel.text is None, f"таблица без образа осталась в ядре: команды {box.host.commands()}"


# ── форма образа ─────────────────────────────────────────────────────────────

_E = LanEntry


@pytest.mark.parametrize("entries, space, prefixes, path", [
    ((_E(1, "awglink", "192.168.1.0/24", "10.241.1.0/24"),), SPACE, PREF, "twin"),
    ((_E(1, "awglink", "192.168.1.0/24", "10.200.1.0/24"),), SPACE, (LanPrefix(1, "10.200.0.0/16"),), "prefix"),
    ((_E(1, "awglink", "192.168.1.0/24", "10.240.1.0/24"), _E(1, "awglink9", "192.168.2.0/24", "10.240.2.0/24")),
     SPACE, PREF, "link"),
    ((_E(16, "awglink", "192.168.1.0/24", "10.240.1.0/24"),), SPACE, (LanPrefix(16, "10.240.0.0/16"),), "entries"),
    ((_E(0, "awglink", "192.168.1.0/24", "10.240.1.0/24"),), SPACE, (LanPrefix(0, "10.240.0.0/16"),), "entries"),
    ((_E(1, 'awg"x', "192.168.1.0/24", "10.240.1.0/24"),), SPACE, PREF, "entries"),
    ((_E(1, "awglink", "192.168.1.0/33", "10.240.1.0/24"),), SPACE, PREF, "entries"),
    (ONE, SPACE, (LanPrefix(1, "10.240.0.0/16"), LanPrefix(1, "10.242.0.0/16")), "prefixes"),
    (ONE, SPACE, (LanPrefix(2, "10.241.0.0/16"),), "prefixes"),
    (ONE, "10.240.0.1/12", PREF, "space"),
    (ONE, "не сеть", PREF, "space"),
], ids=["twin-outside-prefix", "prefix-outside-space", "two-links", "slot-16", "slot-0", "link-quote", "real-bad",
        "prefix-twice", "slot-without-prefix", "space-host-bits", "space-not-net"])
def test_a_shape_outside_the_scheme_is_invalid_and_the_host_is_untouched(box, entries, space, prefixes, path):
    """Сверх типов провода: двойник вне префикса своего слота (перевод в
    адреса чужого слота), префикс вне пространства (guard его не закроет), у
    слота два линка (snat и guard — по одному линку на слот), слот за
    пределом меток, дубль префикса, пространство не сеть. Отказ — словом,
    ядро не тронуто, образ не принят, прежняя таблица стоит."""
    box.lm.put(TWO, SPACE, PREF)
    box.fresh()
    with pytest.raises(ApiError) as ei:
        box.lm.put(entries, space, prefixes)
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": path, "why": "shape"}), ei.value.data
    assert box.host.commands() == [], box.host.commands()
    assert box.kernel.text == GOLDEN and box.lm.put(TWO, SPACE, PREF) is False, "отказ формы сменил принятый образ"


# ── отказ ядра ───────────────────────────────────────────────────────────────

def test_a_refused_check_is_failed_nothing_is_loaded_and_nothing_accepted(box):
    """`nft -c` отверг текст — отказ `failed` с ответом nft, `-f` не звался,
    образ не принят: следующая правка с тем же образом ставит его снова, а
    такт не возвращает отвергнутое."""
    box.kernel.check_fail = Done(1, "", "/dev/stdin:12:9-14: Error: syntax error, unexpected srcnat\n")
    with pytest.raises(ApiError) as ei:
        box.lm.put(TWO, SPACE, PREF)
    assert ei.value.name == "failed" and ei.value.data["cmd"] == "nft", ei.value.data
    assert "unexpected srcnat" in ei.value.data["tail"], ei.value.data
    assert box.host.commands() == [LANMAP_CHECK], box.host.commands()
    assert box.held() is None and box.kernel.text is None
    box.kernel.check_fail = None
    assert box.lm.put(TWO, SPACE, PREF) is True and box.kernel.text == GOLDEN, "непринятый образ счёлся тем же"


def test_a_refused_new_image_keeps_the_previous_one_for_the_tick(box):
    """Новый образ отвергнут — принятым остаётся прежний: такт после
    перезагрузки возвращает то, что стояло, а не отвергнутое и не пустоту."""
    box.lm.put(TWO, SPACE, PREF)
    box.kernel.check_fail = Done(1, "", "Error: Could not process rule: No such file or directory\n")
    with pytest.raises(ApiError):
        box.lm.put(ONE, SPACE, PREF)
    box.kernel.check_fail = None
    box.kernel.reboot()
    box.lm.check()
    assert box.kernel.text == GOLDEN


def test_a_long_refusal_carries_its_end_in_the_tail(box):
    """Ответ nft длиннее 300 знаков: по его началу не понять, есть ли ошибки
    дальше, — в отказе (а с ним в журнале агента) остаётся конец ответа."""
    end = "/dev/stdin:33:11-16: Error: syntax error, unexpected srcnat"
    box.kernel.check_fail = Done(1, "", "/dev/stdin:22:11-14: Error: syntax error\n" + "x" * 400 + "\n" + end + "\n")
    with pytest.raises(ApiError) as ei:
        box.lm.put(TWO, SPACE, PREF)
    assert ei.value.data["tail"].endswith(end), ei.value.data["tail"][-120:]


def test_a_failed_load_after_a_good_check_is_not_accepted(box):
    box.kernel.load_fail = Done(1, "", "Error: Could not process rule: Device or resource busy\n")
    with pytest.raises(ApiError) as ei:
        box.lm.put(TWO, SPACE, PREF)
    assert ei.value.name == "failed" and "resource busy" in ei.value.data["tail"]
    assert box.held() is None, "не вставшее принято образом"


@pytest.mark.parametrize("answer, name", [
    (ApiError("unavailable", {"cmd": "nft"}), "unavailable"),
    (ApiError("timeout", {"cmd": "nft", "after": APPLY_S}), "timeout"),
], ids=["no-nft", "timeout"])
def test_no_nft_or_a_hung_one_is_a_refusal_and_nothing_is_accepted(box, answer, name):
    _nft_answers(box.host, answer)
    with pytest.raises(ApiError) as ei:
        box.lm.put(TWO, SPACE, PREF)
    assert ei.value.name == name and box.held() is None


def test_no_nft_makes_presence_unavailable_not_absent(box):
    """«Не смог посмотреть» — не «таблицы нет»: иначе экран сказал бы, что
    таблицы нет, а агент поставил бы её поверх стоящей."""
    _nft_answers(box.host, ApiError("unavailable", {"cmd": "nft"}))
    with pytest.raises(ApiError) as ei:
        box.lm.present()
    assert ei.value.name == "unavailable"


# ── наличие ──────────────────────────────────────────────────────────────────

def test_presence_is_read_from_the_list_of_tables(box):
    box.kernel.others = ["table inet awg_bot_guard", "table inet awg_lan_map_old"]
    assert box.lm.present() is False, "таблица с похожим именем сочтена своей"
    box.kernel.text = GOLDEN
    assert box.lm.present() is True
    assert set(box.host.commands()) == {LANMAP_LIST}, "наличие читается не по списку таблиц"


# ── такт и старт ─────────────────────────────────────────────────────────────

def test_the_tick_returns_a_removed_table_and_says_so(box, caplog):
    box.lm.put(TWO, SPACE, PREF)
    box.kernel.reboot()
    box.fresh()
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        box.lm.check()
    assert box.kernel.text == GOLDEN
    assert box.host.commands() == [LANMAP_LIST, LANMAP_CHECK, NFT_LOAD], box.host.commands()
    assert any("возвращаю тактом" in r.getMessage() for r in caplog.records), caplog.text


def test_the_start_puts_the_table_back_after_a_reboot(box, caplog):
    """Файла загрузки у таблицы нет: после перезагрузки её ставит старт core
    по образу с диска, до первой правки агента."""
    box.lm.put(TWO, SPACE, PREF)
    box.kernel.reboot()
    box.restart()
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        box.lm.restore()
    assert box.kernel.text == GOLDEN
    assert any("возвращаю при старте" in r.getMessage() for r in caplog.records), caplog.text


def test_a_standing_table_is_only_looked_at_by_the_tick(box):
    box.lm.put(TWO, SPACE, PREF)
    box.fresh()
    box.lm.check()
    box.lm.restore()
    assert box.host.commands() == [LANMAP_LIST, LANMAP_LIST], "стоящая таблица перевыставлена тактом"


def test_with_an_empty_image_tick_and_start_leave_the_kernel_alone(box):
    """Образа нет или он пустой — такт и старт не зовут ничего: таблицу,
    поставленную не core, они не трогают."""
    box.kernel.text = GOLDEN
    box.lm.check()
    box.lm.restore()
    box.lm.put(TWO, SPACE, PREF)
    box.lm.put((), SPACE, ())
    box.kernel.text = GOLDEN
    box.fresh()
    box.lm.check()
    box.restart()
    box.lm.restore()
    assert box.host.commands() == [] and box.kernel.text == GOLDEN


def test_a_tick_that_cannot_put_the_table_back_does_not_fall(box, caplog):
    """Ядро отвергло возврат или nft нет — такт пишет строку в журнал и не
    падает: за ним в том же такте идут остальные ресурсы core."""
    box.lm.put(TWO, SPACE, PREF)
    box.kernel.reboot()
    box.kernel.check_fail = Done(1, "", "Error: syntax error\n")
    with caplog.at_level(logging.WARNING, logger="awgbot.core"):
        box.lm.check()
        _nft_answers(box.host, ApiError("unavailable", {"cmd": "nft"}))
        box.lm.restore()
    told = [r.getMessage() for r in caplog.records if "не возвращена" in r.getMessage()]
    assert len(told) == 2 and "failed" in told[0] and "unavailable" in told[1], told


# ── битый образ на диске ─────────────────────────────────────────────────────

_GOOD_ENTRY = [1, "awglink", "192.168.1.0/24", "10.240.1.0/24"]


@pytest.mark.parametrize("raw", [
    b"{",                                                                             # не JSON
    json.dumps({"gen": 3, "body": ["entries"]}).encode(),                              # образ — не объект
    json.dumps({"gen": 3, "body": {"entries": [_GOOD_ENTRY[:3]], "space": SPACE,
                                   "prefixes": [[1, "10.240.0.0/16"]]}}).encode(),     # запись без двойника
    json.dumps({"gen": 3, "body": {"entries": [["x", *_GOOD_ENTRY[1:]]], "space": SPACE,
                                   "prefixes": [[1, "10.240.0.0/16"]]}}).encode(),     # слот не число
    json.dumps({"gen": 3, "body": {"entries": 5, "space": SPACE, "prefixes": []}}).encode(),   # записи не список
    json.dumps({"gen": 3, "body": {"entries": [_GOOD_ENTRY], "space": SPACE,
                                   "prefixes": [[1, "10.241.0.0/16"]]}}).encode(),     # двойник вне префикса
], ids=["not-json", "not-object", "short-entry", "slot-not-int", "entries-not-list", "twin-outside"])
def test_a_broken_image_on_disk_counts_as_none(box, raw, caplog):
    """Битый образ не роняет старт и такт core (за ними ограждение остальных
    ресурсов) и не ставит в ядро то, что не прошло бы проверку формы: он —
    «образа нет», об этом строка в журнал, следующая правка агента ставит
    таблицу заново."""
    (box.desired.root / f"{RESOURCE}.json").write_bytes(raw)
    box.restart()
    with caplog.at_level(logging.ERROR, logger="awgbot.core"):
        box.lm.restore()
        box.lm.check()
    assert box.host.commands() == [], box.host.commands()
    assert any("не читается" in r.getMessage() for r in caplog.records), caplog.text
    assert box.lm.put(TWO, SPACE, PREF) is True and box.kernel.text == GOLDEN


# ── сквозь провод ────────────────────────────────────────────────────────────

class _Wire:
    def __init__(self, root):
        self.host = FakeHost()
        self.kernel = LanmapKernel(self.host)
        self.core = core_over(self.host, str(root))
        self.link = InProc(self.core.dispatcher, client="agent", part="agent", via="core")
        self.link.hello()
        self.api = remote(route_api.Api, "route", self.link)


@pytest.fixture
def wire(tmp_path):
    return _Wire(tmp_path / "desired")


def test_two_slots_over_the_wire_reach_the_kernel_and_presence_is_seen(wire):
    assert wire.api.lanmap_present() is False
    assert wire.api.lanmap_put(TWO, SPACE, PREF) is True
    assert wire.kernel.text == GOLDEN
    assert wire.api.lanmap_present() is True
    assert wire.api.lanmap_put(TWO, SPACE, PREF) is False
    assert wire.api.lanmap_put((), SPACE, ()) is True and wire.kernel.text is None


def test_a_shape_refusal_over_the_wire_names_the_word(wire):
    with pytest.raises(RemoteError) as ei:
        wire.api.lanmap_put((LanEntry(1, "awglink", "192.168.1.0/24", "10.241.1.0/24"),), SPACE, PREF)
    assert (ei.value.name, ei.value.data.get("path")) == ("invalid", "twin"), ei.value.data
    assert wire.host.commands() == []


def _entry(slot, n=1):
    return {"slot": slot, "link": f"awglink{slot}", "real": f"192.168.{n % 256}.0/24", "twin": f"10.240.{n % 256}.0/24"}


@pytest.mark.parametrize("params, path", [
    ({"entries": [_entry(LAN_SLOT_MAX + 1)], "space": SPACE, "prefixes": [{"slot": 1, "prefix": "10.240.0.0/16"}]},
     "$.entries[0].slot"),
    ({"entries": [_entry(1)], "space": SPACE, "prefixes": [{"slot": LAN_SLOT_MAX + 1, "prefix": "10.240.0.0/16"}]},
     "$.prefixes[0].slot"),
    ({"entries": [_entry(1)], "space": SPACE,
      "prefixes": [{"slot": 1, "prefix": f"10.{240 + n}.0.0/16"} for n in range(LAN_SLOT_MAX + 1)]}, "$.prefixes"),
    ({"entries": [_entry(1, n) for n in range(LAN_ENTRIES + 1)], "space": SPACE,
      "prefixes": [{"slot": 1, "prefix": "10.240.0.0/16"}]}, "$.entries"),
    ({"entries": [_entry(1)], "space": "10.240.0.0", "prefixes": [{"slot": 1, "prefix": "10.240.0.0/16"}]},
     "$.space"),
], ids=["entry-slot-above", "prefix-slot-above", "too-many-prefixes", "too-many-entries", "space-not-net"])
def test_values_out_of_the_contract_are_invalid_before_the_kernel(wire, params, path):
    """Слот за пределом — бит метки за 0x8000 и зона conntrack за 256;
    записей и префиксов сверх предела — ответ не по договору. Отказ кодека
    до модуля, ядро не тронуто."""
    with pytest.raises(RemoteError) as ei:
        wire.link.call("route.lanmap_put", params)
    assert ei.value.name == "invalid" and str(ei.value.data.get("path")).startswith(path), ei.value.data
    assert wire.host.commands() == [], wire.host.commands()


def test_the_stub_refuses_a_slot_above_the_limit_without_sending(wire):
    with pytest.raises(ValueError):
        wire.api.lanmap_put((LanEntry(LAN_SLOT_MAX + 1, "awglink", "192.168.1.0/24", "10.240.1.0/24"),), SPACE, PREF)
    assert wire.host.commands() == []


def test_the_core_tick_and_start_return_the_table(wire):
    wire.api.lanmap_put(TWO, SPACE, PREF)
    wire.kernel.reboot()
    wire.core.check()
    assert wire.kernel.text == GOLDEN, "такт core не вернул таблицу"
    wire.kernel.reboot()
    wire.core.restore()
    assert wire.kernel.text == GOLDEN, "старт core не поставил таблицу"


# ── фасад на хосте: через core ───────────────────────────────────────────────

FACADE = list(TWO)
FACADE_PREF = {1: "10.240.0.0/16", 2: "10.241.0.0/16"}


@pytest.fixture
def host_core(core_inproc):
    """Core прежнего кода (`coreclient`) с таблицей адресов в туннеле в ядре
    подставного хоста; подключена последней — `nft -f -` её."""
    core_inproc.lanmap = LanmapKernel(core_inproc.host)
    return core_inproc


def test_the_facade_on_the_host_goes_to_core(host_core):
    from awgbot.infra import routing
    assert routing.lanmap.put(FACADE, SPACE, FACADE_PREF) is True
    assert host_core.lanmap.text == GOLDEN and routing.lanmap.present() is True
    assert routing.lanmap.put(list(reversed(FACADE)), SPACE, FACADE_PREF) is False
    assert [c for c in host_core.calls if c.startswith("route.lanmap")] == \
        ["route.lanmap_put", "route.lanmap_present", "route.lanmap_put"], host_core.calls


def test_the_facade_turns_core_refusals_into_layer_errors(host_core):
    """Отказ ядра — `RoutingError` со словами nft (их кладёт в карточку
    сверка домена); значение не по форме — тоже ошибка слоя, а не
    `RemoteError` наружу; нет nft — `RoutingUnavailable`."""
    from awgbot.infra import routing
    host_core.lanmap.check_fail = Done(1, "", "Error: syntax error, unexpected srcnat\n")
    with pytest.raises(routing.RoutingError, match="unexpected srcnat"):
        routing.lanmap.put(FACADE, SPACE, FACADE_PREF)
    host_core.lanmap.check_fail = None
    with pytest.raises(routing.RoutingError, match="invalid"):
        routing.lanmap.put([LanEntry(1, "awglink", "192.168.1.0/24", "10.241.1.0/24")], SPACE, FACADE_PREF)
    with pytest.raises(routing.RoutingError):
        routing.lanmap.put([LanEntry(LAN_SLOT_MAX + 1, "awglink", "192.168.1.0/24", "10.240.1.0/24")], SPACE,
                           {LAN_SLOT_MAX + 1: "10.240.0.0/16"})
    _nft_answers(host_core.host, ApiError("unavailable", {"cmd": "nft"}))
    with pytest.raises(routing.RoutingUnavailable):
        routing.lanmap.put(FACADE, SPACE, FACADE_PREF)
    assert host_core.lanmap.text is None


# ── гость: таблица зоны своими руками ────────────────────────────────────────

@pytest.fixture
def zone(monkeypatch, core_inproc):
    """Зона гостя с таблицей адресов в туннеле в её ядре. Мимо запуска команд
    зоны таблицу не поставить: прямой `nft` этого процесса — ошибка теста (на
    машине с nft он ушёл бы в ядро машины, где идёт набор)."""
    from awgbot.infra import nftjson
    from tests.unit._routing_zone import Zone

    def bypass(args, **kw):
        raise AssertionError(f"гость зовёт nft мимо запуска команд зоны: nft {' '.join(args)}")
    monkeypatch.setattr(nftjson, "run", bypass)
    real_which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: "/usr/sbin/nft" if name == "nft"
                        else real_which(name, *a, **k))
    z = Zone(monkeypatch)
    z.lanmap = LanmapKernel(z.host)
    z.core_calls = lambda: [c for c in core_inproc.calls if c.startswith("route.lanmap")]
    return z


def _nft_runs(zone, since=0):
    return [a for a, _ in zone.runs[since:] if a[0] == "nft"]


def test_the_guest_puts_the_table_into_the_zone_and_never_calls_core(zone):
    """Гость ставит таблицу в ядро своей зоны тем же рендером: core не
    зовётся (его образ — образ хоста, его такт вернул бы перевод гостя в
    ядро хоста)."""
    from awgbot.infra import routing
    assert routing.lanmap.put(FACADE, SPACE, FACADE_PREF) is True
    assert zone.lanmap.text == GOLDEN
    assert LANMAP_CHECK in _nft_runs(zone) and NFT_LOAD in _nft_runs(zone), _nft_runs(zone)
    assert zone.core_calls() == [], zone.core_calls()


def test_the_guest_puts_the_same_table_once(zone):
    from awgbot.infra import routing
    routing.lanmap.put(FACADE, SPACE, FACADE_PREF)
    n = len(zone.runs)
    assert routing.lanmap.put(FACADE, SPACE, FACADE_PREF) is False
    assert _nft_runs(zone, n) == [], _nft_runs(zone, n)


def test_the_guest_takes_the_table_down_even_after_a_restart(zone):
    """Пустой образ — `delete table`; перезапуск гостя (памяти о поставленном
    нет) не оставляет стоящую таблицу в зоне."""
    from awgbot.infra import routing
    routing.lanmap.put(FACADE, SPACE, FACADE_PREF)
    assert routing.lanmap.put([], SPACE, {}) is True
    assert LANMAP_DROP in _nft_runs(zone) and zone.lanmap.text is None
    routing.lanmap.put(FACADE, SPACE, FACADE_PREF)
    zone.restart()
    routing.lanmap.put([], SPACE, {})
    assert zone.lanmap.text is None, "после перезапуска гостя таблица осталась в зоне"
    assert zone.core_calls() == []


def test_a_guest_refusal_of_nft_is_said_and_not_loaded(zone):
    from awgbot.infra import routing
    zone.lanmap.check_fail = Done(1, "", "Error: syntax error, unexpected srcnat\n")
    with pytest.raises(routing.RoutingError, match="unexpected srcnat"):
        routing.lanmap.put(FACADE, SPACE, FACADE_PREF)
    assert NFT_LOAD not in _nft_runs(zone) and zone.lanmap.text is None


def test_a_guest_refuses_a_twin_outside_its_prefix_before_nft(zone):
    from awgbot.infra import routing
    with pytest.raises(routing.RoutingError, match="twin"):
        routing.lanmap.put([LanEntry(1, "awglink", "192.168.1.0/24", "10.241.1.0/24")], SPACE, FACADE_PREF)
    assert _nft_runs(zone) == []


def test_a_guest_without_nft_is_unavailable(zone):
    """Зона без nftables: таблицы нет и быть не может — `RoutingUnavailable`
    (сверка домена с пустыми записями это отказом не считает)."""
    from awgbot.infra import routing
    zone.missing.add("nft")
    with pytest.raises(routing.RoutingUnavailable):
        routing.lanmap.put(FACADE, SPACE, FACADE_PREF)
    with pytest.raises(routing.RoutingUnavailable):
        routing.lanmap.present()
