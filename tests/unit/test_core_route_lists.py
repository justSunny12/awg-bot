"""Модуль core/route/lists: списки доменов транзита — конфиг резолвера «домен → наборы».

Проверяется над подставным хостом (`tests/corekit.py`: `FakeHost`): что
оказалось в файле резолвера и с какими правами, какие программы запущены и в
каком порядке, что принято в хранилище образов.

Цена ошибки. Домен с переводом строки внутри — лишняя директива в конфиге
резолвера, который работает от root: подмена адреса банка у всех
пользователей (`address=`), увод их запросов на чужой сервер имён
(`server=`), затёртый файл хоста (`pid-file=`). Две директивы на один домен —
резолвер применяет одну, и домен молча выпадает из части наборов: добавивший
его себе ломает маршрутизацию остальным. Строка общего домена, растущая с
числом профилей, — однажды длиннее предела резолвера, и он отвергает конфиг
целиком: DNS лежит у всех. Рестарт без смены содержимого — кэш имён падает
у всех по каждой сверке. Конфиг, не принятый резолвером, оставленный на
месте, — резолвер не поднимется до следующей удачной команды: DNS лежит у
всех. Отказ, после которого образ всё равно принят, — повтор той же команды
ничего не делает, и списки так и не доходят до резолвера.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from awgbot.common import timeouts
from awgbot.core import server
from awgbot.core.desired import Desired
from awgbot.core.os.host import Done
from awgbot.core.route import api as route_api
from awgbot.core.route import lists as L
from awgbot.core.route.lists import CONF, CONF_DIR_ARG, HEAD, PINNED, RESOURCE, Lists, body_of, is_domain, render
from awgbot.core.route.model import DOMAINS, LISTS, DomainList
from awgbot.proto.client import remote
from awgbot.proto.errors import ApiError, RemoteError
from awgbot.proto.ops import time_ms
from awgbot.proto.transport.inproc import InProc
from tests.corekit import File, FakeHost, core_over

pytestmark = pytest.mark.unit

REF = "4#inet#awg_bot_route#"
TEST = ("dnsmasq", "--test", CONF_DIR_ARG)
RESTART = ("systemctl", "restart", "dnsmasq")
OLD = b"# prior\nnftset=/old.ru/4#inet#awg_bot_route#vpn_base\n"


def _name(n: int) -> str:
    """Имя длиной ровно `n` знаков: метки по 63 и меньше, в конце `.ru`."""
    labels, left = [], n - 3
    while left > 0:
        size = min(63, left)
        labels.append("a" * size)
        left -= size + 1
    name = ".".join(labels) + ".ru"
    return name if len(name) == n else name[:-3] + "a.ru"[-(n - len(name) + 3):]


def _dl(name, *domains):
    return DomainList(name, tuple(domains))


def _text(*lists):
    return render(body_of(list(lists)))


def _directives(text: str) -> list[str]:
    return [ln for ln in text.split("\n") if ln and not ln.startswith("#")]


# ── форма домена ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("domain", [
    "a.ru", "ok.ru", "a-b.c-d.ru", "xn--p1ai.xn--p1ai", "1c.ru", "a" * 63 + ".ru", _name(253),
], ids=["short", "plain", "dashes-inside", "punycode", "digit-first", "label-63", "name-253"])
def test_is_domain_takes_ready_domains(domain):
    assert is_domain(domain) is True, domain


BAD_DOMAINS = [
    pytest.param("a.ru/4#inet#t#s\naddress=/bank.ru/203.0.113.66\nnftset=/b.ru", id="newline-address"),
    pytest.param("a.ru/x\npid-file=/etc/x\n#", id="newline-pid-file"),
    pytest.param("a.ru\nserver=203.0.113.53", id="newline-server"),
    pytest.param("a.ru\n", id="newline-tail"),
    pytest.param("a\n.ru", id="newline-in-label"),
    pytest.param("a.ru/x", id="slash"),
    pytest.param("a.ru#x", id="hash"),
    pytest.param("a ru.com", id="space"),
    pytest.param("a.r\ru", id="carriage-return"),
    pytest.param("localhost", id="one-label"),
    pytest.param("my_host.ru", id="underscore"),
    pytest.param("a" * 64 + ".ru", id="label-64"),
    pytest.param(_name(254), id="name-254"),
    pytest.param("-a.ru", id="leading-dash"),
    pytest.param("a-.ru", id="trailing-dash"),
    pytest.param("A.ru", id="upper-case"),
    pytest.param("a..ru", id="empty-label"),
    pytest.param("a.ru.", id="trailing-dot"),
    pytest.param("", id="empty"),
]


@pytest.mark.parametrize("domain", BAD_DOMAINS)
def test_is_domain_refuses_anything_else(domain):
    assert is_domain(domain) is False, repr(domain)


@pytest.mark.parametrize("value", [None, 5, b"a.ru", ["a.ru"]], ids=["none", "int", "bytes", "list"])
def test_is_domain_refuses_what_is_not_a_string(value):
    assert is_domain(value) is False


# ── образ: body_of ───────────────────────────────────────────────────────────
def test_body_keeps_the_order_of_lists_and_sorts_domains_without_repeats():
    """Порядок списков — как в команде (общий первым: он же первым идёт в
    строке домена), домены внутри — по алфавиту и без повторов: один и тот же
    список в другом порядке — тот же образ, и повтор не дёргает резолвер."""
    body = body_of([_dl("vpn_u7", "z.ru", "a.ru", "z.ru"), _dl("vpn_base", "b.ru", "a.ru")])
    assert body == [["vpn_u7", ["a.ru", "z.ru"]], ["vpn_base", ["a.ru", "b.ru"]]], body
    assert body_of([]) == []
    assert body_of([_dl("vpn_base")]) == [["vpn_base", []]]


def test_a_set_named_twice_is_invalid():
    """Два списка одного набора — какой из них правда? Отказ, а не склейка:
    вызывающий собирает списки по профилям, и повтор имени — его ошибка."""
    with pytest.raises(ApiError) as ei:
        body_of([_dl("vpn_base", "a.ru"), _dl("vpn_base", "b.ru")])
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "lists", "why": "name"}), ei.value


@pytest.mark.parametrize("name", ["", "1vpn", "vpn base", "vpn#x", "vpn,x", "vpn/x", "a" * 32, "set", "vpn\n"],
                         ids=["empty", "digit-first", "space", "hash", "comma", "slash", "long", "word", "newline"])
def test_a_set_name_out_of_shape_is_invalid(name):
    """Имя набора идёт в директиву резолвера после `#` и через запятую с
    другими: `#`, `,`, `/`, перевод строки внутри имени — чужие поля или чужие
    строки конфига."""
    with pytest.raises(ApiError) as ei:
        body_of([_dl(name, "a.ru")])
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "lists", "why": "name"}), ei.value


@pytest.mark.parametrize("domain", BAD_DOMAINS)
def test_a_domain_out_of_shape_is_invalid_for_the_whole_command(domain):
    """Негодный домен не отсеивается, а отвергает команду: отсеивает
    вызывающий, а core — последний рубеж перед конфигом от root."""
    with pytest.raises(ApiError) as ei:
        body_of([_dl("vpn_base", "ok.ru"), _dl("vpn_u2", "ok.ru", domain)])
    assert (ei.value.name, ei.value.data) == ("invalid", {"path": "lists", "why": "domain"}), ei.value


def test_domains_over_the_limit_across_all_lists_are_refused():
    """Предел — на все списки команды разом (по уникальным в каждом списке):
    ровно предел — годится, на один больше — `limit`. Повторы внутри списка
    в счёт не идут."""
    half = DOMAINS // 2
    first = [f"d{i}.ru" for i in range(half)]
    second = [f"e{i}.ru" for i in range(DOMAINS - half)]
    assert len(body_of([_dl("vpn_base", *first, *first), _dl("vpn_u2", *second)])[1][1]) == DOMAINS - half
    with pytest.raises(ApiError) as ei:
        body_of([_dl("vpn_base", *first), _dl("vpn_u2", *second, "one-more.ru")])
    assert (ei.value.name, ei.value.data) == ("limit", {"why": "domains", "max": DOMAINS}), ei.value


# ── текст: render ────────────────────────────────────────────────────────────
def test_common_list_goes_to_the_common_set_and_personal_to_its_own():
    """Общий список — в общий набор (по нему метится трафик всех включённых),
    личный домен — в набор добавившего: у остальных он мимо шлюза."""
    text = _text(_dl("vpn_base", "blocked.com"), _dl("vpn_u2", "example.com"))
    assert _directives(text) == [f"nftset=/blocked.com/{REF}vpn_base", f"nftset=/example.com/{REF}vpn_u2"], text


def test_the_set_reference_names_the_family_the_table_and_the_set():
    """Резолвер пишет в набор nftables по ссылке «вид#семейство#таблица#набор»:
    набор без таблицы транзита в ссылке он искал бы не там — и не нашёл:
    наученного не было бы вовсе, а конфиг при этом принят."""
    assert L.set_ref("vpn_base") == "4#inet#awg_bot_route#vpn_base"
    assert _directives(_text(_dl("vpn_base", "a.ru"))) == ["nftset=/a.ru/4#inet#awg_bot_route#vpn_base"]
    assert "ipset=" not in _text(_dl("vpn_base", "a.ru"), _dl("vpn_u2", "b.ru")), "директива прежнего вида"


def test_a_domain_of_several_lists_gets_one_line_with_sets_in_list_order():
    """Домен и в общем, и в личных списках — ОДНА строка со всеми наборами в
    порядке списков (общий первым), без повторов. Резолвер применяет для
    домена только одну директиву: две разных — и домен попал бы лишь в один
    набор, а добавивший его себе ломал бы маршрутизацию остальным."""
    text = _text(_dl("vpn_base", "example.com"), _dl("vpn_u10", "example.com"), _dl("vpn_u2", "example.com"))
    lines = [ln for ln in _directives(text) if "example.com" in ln]
    assert lines == [f"nftset=/example.com/{REF}vpn_base,{REF}vpn_u10,{REF}vpn_u2"], lines


def test_a_body_repeating_a_set_or_a_domain_still_gives_one_reference():
    """Образ, прочитанный с диска, мог быть собран не `body_of`: повтор набора
    или домена в нём не даёт двух ссылок в строке."""
    text = render([["vpn_base", ["a.ru", "a.ru"]], ["vpn_base", ["a.ru"]]])
    assert _directives(text) == [f"nftset=/a.ru/{REF}vpn_base"], text


def test_empty_lists_give_only_the_head():
    """Ни общего списка, ни личных — директив нет, но файл остаётся читаемым
    человеком: шапка и пустая строка в конце."""
    want = "\n".join([*HEAD, ""])
    assert render(body_of([])) == want
    assert render(body_of([_dl("vpn_base"), _dl("vpn_u2")])) == want


def test_the_text_is_deterministic():
    """Тот же набор списков в другом порядке доменов — байт в байт тот же
    файл: иначе каждая сверка выглядела бы как изменение и роняла кэш имён."""
    a = _text(_dl("vpn_base", "b.com", "a.com"), _dl("vpn_u7", "z.com"), _dl("vpn_u3", "c.com"))
    b = _text(_dl("vpn_base", "a.com", "b.com", "a.com"), _dl("vpn_u7", "z.com"), _dl("vpn_u3", "c.com"))
    assert a == b


def test_the_head_explains_the_current_model():
    """Шапку читает человек, полезший в конфиг резолвера, — ровно тот, кого
    нельзя вводить в заблуждение. Описание упразднённой модели («ЗАРУБЕЖНЫЙ
    адрес… чего в наборе нет — уходит на шлюз») противоположно правде."""
    head = "\n".join(ln for ln in _text(_dl("vpn_base", "gosuslugi.ru")).splitlines() if ln.startswith("#"))
    assert "РОССИЙСКИЙ адрес" in head and "поддомены" in head, head
    assert "ЗАРУБЕЖНЫЙ" not in head, "описание упразднённой модели"
    assert "Чего в наборе нет" not in head


# Резолвер отвергает конфиг ЦЕЛИКОМ, если строка длиннее ~1024 байт: DNS лежит
# у всех пользователей, а не у одного профиля.
LINE_MAX = 1024


def test_a_common_domain_line_does_not_grow_with_the_number_of_profiles():
    """200 профилей с личными списками и 500 общих доменов — ни одна строка
    не длиннее предела, а строка общего домена не длиннее, чем при одном
    профиле. Прежняя раскладка (набор каждому профилю, все — в строке общего
    домена) упиралась в предел на нескольких десятках профилей."""
    base = [f"site{i}.ru" for i in range(500)]
    personal = {cid: [f"own{cid}-{j}.ru" for j in range(3)] for cid in range(1, 201)}
    many = _directives(_text(_dl("vpn_base", *base), *(_dl(f"vpn_u{c}", *d) for c, d in personal.items())))
    one = _directives(_text(_dl("vpn_base", *base), _dl("vpn_u1", *personal[1])))
    common = [ln for ln in many if ln.split("/")[1] in set(base)]
    assert len(common) == 500
    assert max(len(ln.encode()) for ln in many) <= LINE_MAX, max(many, key=len)
    assert max(len(ln) for ln in common) == max(len(ln) for ln in one if ln.split("/")[1] in set(base)), \
        "строка общего домена растёт с числом профилей"


def test_a_personal_domain_line_grows_only_with_those_who_added_it():
    """Личный домен, добавленный N профилями, несёт N ссылок — не больше:
    число прочих профилей в его строку не входит."""
    for n in (1, 5, 40):
        lists = [_dl("vpn_base", "gosuslugi.ru"), *(_dl(f"vpn_u{c}", "shared.ru") for c in range(1, n + 1)),
                 *(_dl(f"vpn_u{c}", f"own{c}.ru") for c in range(1000, 1200))]
        line = next(ln for ln in _directives(_text(*lists)) if "/shared.ru/" in ln)
        assert line.split("/")[2].split(",") == [f"{REF}vpn_u{c}" for c in range(1, n + 1)], (n, line)


@pytest.mark.parametrize("body", [
    [["vpn_base", ["a.ru\nserver=203.0.113.53"]]],
    [["vpn_base", ["A.ru"]]],
    [["vpn_base", [5]]],
    [["vpn base", ["a.ru"]]],
    [["vpn#x", ["a.ru"]]],
    [[5, ["a.ru"]]],
    [["vpn_base", "a.ru"]],
    [["vpn_base", None]],
], ids=["domain-newline", "domain-upper", "domain-int", "name-space", "name-hash", "name-int",
        "domains-string", "domains-none"])
def test_a_body_out_of_shape_is_value_error(body):
    """Образ мог быть прочитан с диска (правленый руками, битый): форма
    проверяется и у текста — иначе домен с переводом строки дошёл бы до
    конфига резолвера в обход `body_of`."""
    with pytest.raises(ValueError):
        render(body)


# ── применение: Lists.put ────────────────────────────────────────────────────
class _Box:
    """Модуль списков над подставным хостом; принятое — в `root/desired`.
    `again()` — новый процесс core над тем же каталогом и тем же хостом."""

    def __init__(self, root: Path, host=None, *, conf=CONF, unit="dnsmasq"):
        self.root = root
        self.host = host or FakeHost()
        self.desired = Desired(root / "desired")
        self.desired.open()
        self.conf, self.unit = conf, unit
        self.lists = Lists(self.host, self.desired, conf=conf, unit=unit)

    def again(self):
        return _Box(self.root, self.host, conf=self.conf, unit=self.unit)

    def file(self):
        f = self.host.files.get(self.conf)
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

    def pin(self):
        """Обвязка транзита закреплена на хосте своим юнитом."""
        self.host.files[PINNED] = File(b"[Unit]\n", 0o644)


@pytest.fixture
def box(tmp_path):
    return _Box(tmp_path)


TWO = (_dl("vpn_base", "gosuslugi.ru", "ozon.ru"), _dl("vpn_u2", "ozon.ru", "lk.bank.ru"))


def test_first_put_writes_the_file_checks_it_and_restarts_once(box):
    """Первый раз: файл с текстом сборщика и правами 0644 (резолвер читает его
    после сброса прав), затем проверка резолвером и один рестарт — ровно эти
    шаги в этом порядке."""
    assert box.lists.put(TWO) is True
    text = _text(*TWO)
    assert box.file() == text.encode(), box.file()
    assert box.host.files[CONF].mode == 0o644, oct(box.host.files[CONF].mode)
    assert [(e.kind, e.path or e.argv) for e in box.host.events] == [("write", CONF), ("run", TEST),
                                                                     ("run", RESTART)], box.host.events
    assert box.held() == (1, body_of(list(TWO))), box.held()


def test_a_repeat_touches_nothing(box):
    """Сверка шлёт списки каждый раз: тот же образ — ни записи, ни проверки,
    ни рестарта (рестарт роняет кэш имён у всех)."""
    box.lists.put(TWO)
    n = box.mark()
    assert box.lists.put(TWO) is False
    assert box.since(n) == [], box.since(n)
    again = box.again()
    assert again.lists.put(TWO) is False and box.since(n) == [], "после перезапуска core тот же образ тронул хост"


def test_changed_lists_are_a_new_generation_with_one_restart(box):
    box.lists.put(TWO)
    n = box.mark()
    more = (*TWO, _dl("vpn_u7", "kino.ru"))
    assert box.lists.put(more) is True
    assert box.file() == _text(*more).encode()
    assert box.runs(n) == [TEST, RESTART], box.runs(n)
    assert box.held()[0] == 2


@pytest.mark.parametrize("conf", ["/srv/dns/lists.conf", "/etc/dnsmasq.d/sub/lists.conf",
                                  "/etc/dnsmasq.d.old/lists.conf"], ids=["elsewhere", "subfolder", "lookalike"])
def test_a_file_outside_the_resolver_folder_is_checked_by_itself(tmp_path, conf):
    """Файл не в каталоге резолвера — проверка самим файлом: проверка каталога
    его не увидела бы и пропустила бы что угодно. Похожее имя каталога и
    подкаталог — тоже «не в каталоге»."""
    b = _Box(tmp_path, conf=conf)
    b.lists.put(TWO)
    assert b.runs() == [("dnsmasq", "--test", "--conf-file=" + conf), RESTART], b.runs()
    assert b.file() == _text(*TWO).encode()


def test_another_unit_name_is_restarted(tmp_path):
    b = _Box(tmp_path, unit="dnsmasq@users.service")
    b.lists.put(TWO)
    assert b.runs()[-1] == ("systemctl", "restart", "dnsmasq@users.service"), b.runs()


@pytest.mark.parametrize("unit", ["", "-x", "--no-block", "dns masq", "dns/masq", "dnsmasq;id", "d" * 65],
                         ids=["empty", "dash", "option", "space", "slash", "semicolon", "long"])
def test_a_unit_name_out_of_shape_is_value_error_at_build(tmp_path, unit):
    """Имя службы идёт строкой в `systemctl restart` от root: имя с дефиса —
    ключ команды, а не служба. Не по форме — модуль не собирается вовсе."""
    d = Desired(tmp_path / "desired")
    d.open()
    with pytest.raises(ValueError):
        Lists(FakeHost(), d, unit=unit)


@pytest.mark.parametrize("lists", [
    (_dl("vpn_base", "a.ru\nserver=203.0.113.53"),),
    (_dl("vpn base", "a.ru"),),
    (_dl("vpn_base", "a.ru"), _dl("vpn_base", "b.ru")),
], ids=["domain", "name", "twice"])
def test_lists_out_of_shape_touch_neither_the_host_nor_the_image(box, lists):
    box.host.files[CONF] = File(OLD, 0o644)
    with pytest.raises(ApiError) as ei:
        box.lists.put(lists)
    assert ei.value.name == "invalid", ei.value
    assert box.host.events == [] and box.file() == OLD and box.held() is None


# ── отказ проверки: прежний файл, без рестарта, образ не принят ──────────────
def _refuse_test(host):
    host.on(("dnsmasq", "--test"), Done(1, "", "dnsmasq: bad option at line 7 of /etc/dnsmasq.d/x.conf"))


def test_a_refused_check_puts_the_old_file_back_and_does_not_restart(box):
    """Резолвер не принял конфиг: прежний файл байт в байт (иначе резолвер,
    перезапущенный кем угодно, не поднялся бы), рестарта не было, отказ
    `failed` с хвостом вывода, образ не принят."""
    box.host.files[CONF] = File(OLD, 0o644)
    _refuse_test(box.host)
    with pytest.raises(ApiError) as ei:
        box.lists.put(TWO)
    assert ei.value.name == "failed", ei.value
    assert {k: ei.value.data[k] for k in ("cmd", "why", "code")} == {"cmd": "dnsmasq", "why": "test", "code": 1}
    assert "bad option" in ei.value.data["tail"], ei.value.data
    assert box.file() == OLD, "после отказа проверки файл не прежний"
    assert RESTART not in box.runs(), box.runs()
    assert box.held() is None, "образ принят, хотя резолвер его не принял"


def test_a_refused_check_without_a_previous_file_leaves_no_file(box):
    _refuse_test(box.host)
    with pytest.raises(ApiError):
        box.lists.put(TWO)
    assert box.file() is None, "новый файл остался после отказа проверки"
    assert box.host.kinds() == ["write", "run", "remove"], box.host.events


def test_after_a_refused_check_the_same_command_tries_again(box):
    """Повтор той же команды пишет и проверяет заново — и проходит, когда
    резолвер стал принимать (починили его настройки)."""
    _refuse_test(box.host)
    for _ in range(2):
        n = box.mark()
        with pytest.raises(ApiError):
            box.lists.put(TWO)
        assert box.runs(n) == [TEST], "повтор не проверял конфиг заново"
    box.host.on(("dnsmasq", "--test"), Done(0, "dnsmasq: syntax check OK.", ""))
    n = box.mark()
    assert box.lists.put(TWO) is True
    assert box.runs(n) == [TEST, RESTART] and box.file() == _text(*TWO).encode()
    assert box.held()[0] == 1


@pytest.mark.parametrize("failure", [
    ApiError("unavailable", {"cmd": "dnsmasq"}),
    ApiError("failed", {"cmd": "dnsmasq", "why": "timeout", "tail": ""}),
], ids=["no-program", "timeout"])
def test_a_check_that_could_not_run_keeps_the_old_file(box, failure):
    """Резолвера на хосте нет или проверка не уложилась: отказ как есть,
    прежний файл на месте, рестарта нет, образ не принят."""
    box.host.files[CONF] = File(OLD, 0o644)
    box.host.on(("dnsmasq",), failure)
    with pytest.raises(ApiError) as ei:
        box.lists.put(TWO)
    assert ei.value is failure, ei.value
    assert box.file() == OLD and RESTART not in box.runs() and box.held() is None


# ── отказ рестарта: прежний файл и ещё один рестарт на нём ───────────────────
def test_a_failed_restart_puts_the_old_file_back_and_restarts_on_it(box):
    """Резолвер с новым файлом не поднялся и, скорее всего, лежит: прежний
    файл — и второй рестарт уже на нём. Без второго рестарта DNS не было бы
    у всех до следующей команды."""
    box.host.files[CONF] = File(OLD, 0o644)
    seen = []

    def restart(argv, stdin):
        seen.append(box.file())
        return Done(1, "", "Job for dnsmasq.service failed") if len(seen) == 1 else Done(0, "", "")
    box.host.on(RESTART, restart)
    with pytest.raises(ApiError) as ei:
        box.lists.put(TWO)
    assert ei.value.name == "failed", ei.value
    assert {k: ei.value.data[k] for k in ("cmd", "why", "code")} == {"cmd": "systemctl", "why": "restart",
                                                                      "code": 1}
    assert box.runs() == [TEST, RESTART, RESTART], box.runs()
    assert seen == [_text(*TWO).encode(), OLD], "второй рестарт шёл не на прежнем файле"
    assert box.file() == OLD and box.held() is None


def test_a_failed_restart_without_a_previous_file_removes_the_new_one(box):
    box.host.on(RESTART, Done(1, "", "failed"))
    with pytest.raises(ApiError):
        box.lists.put(TWO)
    assert box.file() is None and box.runs() == [TEST, RESTART, RESTART], box.runs()


def test_after_a_failed_restart_the_same_command_passes_once_fixed(box):
    box.host.on(RESTART, Done(1, "", "failed"))
    with pytest.raises(ApiError):
        box.lists.put(TWO)
    box.host.on(RESTART, Done(0, "", ""))
    n = box.mark()
    assert box.lists.put(TWO) is True, "после починки та же команда не прошла"
    assert box.runs(n) == [TEST, RESTART] and box.file() == _text(*TWO).encode()


def test_no_systemctl_still_puts_the_old_file_back(box, caplog):
    """`systemctl` нет (или он не отвечает): прежний файл, отказ `unavailable`,
    второй сбой — строкой в журнал, а не вместо первого отказа."""
    box.host.files[CONF] = File(OLD, 0o644)
    box.host.on(("systemctl",), ApiError("unavailable", {"cmd": "systemctl"}))
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        with pytest.raises(ApiError) as ei:
            box.lists.put(TWO)
    assert ei.value.name == "unavailable", ei.value
    assert box.file() == OLD and box.held() is None
    assert any("не перезапущен" in r.getMessage() for r in caplog.records), caplog.text


# ── ручная правка файла при том же образе ────────────────────────────────────
@pytest.mark.parametrize("edit", [b"# manual\nserver=203.0.113.53\n", None], ids=["edited", "removed"])
def test_a_repeat_brings_a_hand_edited_file_back_and_answers_false(box, edit):
    """Образ тот же, а файл правили руками или сняли: команда приводит файл
    (проверка и рестарт), ответ — `False`: списки не менялись."""
    box.lists.put(TWO)
    if edit is None:
        del box.host.files[CONF]
    else:
        box.host.files[CONF] = File(edit, 0o644)
    n = box.mark()
    assert box.lists.put(TWO) is False
    assert box.file() == _text(*TWO).encode(), "файл не приведён к принятому"
    assert box.runs(n) == [TEST, RESTART], box.runs(n)
    assert box.held()[1] == body_of(list(TWO))


# ── такт: Lists.check ────────────────────────────────────────────────────────
def test_check_without_an_image_does_nothing(box):
    box.pin()
    box.lists.check()
    assert box.host.events == [] and box.file() is None


def test_check_without_the_pinned_routing_unit_does_nothing(box):
    """Обвязку транзита откатили (юнита нет) — резолвера может не быть вовсе:
    такт файл не возвращает и резолвер не трогает."""
    box.lists.put(TWO)
    del box.host.files[CONF]
    n = box.mark()
    box.lists.check()
    assert box.since(n) == [] and box.file() is None


@pytest.mark.parametrize("edit", [b"# manual\n", None], ids=["edited", "removed"])
def test_check_brings_back_a_diverged_file_with_check_and_restart(box, edit, caplog):
    box.lists.put(TWO)
    box.pin()
    if edit is None:
        del box.host.files[CONF]
    else:
        box.host.files[CONF] = File(edit, 0o644)
    n = box.mark()
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        box.lists.check()
    assert box.file() == _text(*TWO).encode()
    assert box.runs(n) == [TEST, RESTART], box.runs(n)
    assert any("разошёлся" in r.getMessage() for r in caplog.records), caplog.text


def test_check_with_the_file_in_place_runs_nothing(box):
    """Файл совпадает с принятым — ни одного запуска: такт идёт раз в минуту,
    и рестарт на каждом ронял бы кэш имён у всех."""
    box.lists.put(TWO)
    box.pin()
    n = box.mark()
    for _ in range(3):
        box.lists.check()
    assert box.since(n) == [], box.since(n)


def test_check_with_an_image_out_of_shape_leaves_the_file_and_logs(box, caplog):
    """Принятый образ на диске правили (домен с переводом строки): такт файл
    не трогает и пишет строку в журнал — образ с диска в конфиг от root не
    идёт."""
    box.lists.put(TWO)
    box.pin()
    path = box.root / "desired" / f"{RESOURCE}.json"
    path.write_text(json.dumps({"gen": 1, "body": [["vpn_base", ["a.ru\nserver=203.0.113.53"]]]}))
    box.host.files[CONF] = File(b"# manual\n", 0o644)
    n = box.mark()
    with caplog.at_level(logging.INFO, logger="awgbot.core"):
        box.lists.check()
    assert box.since(n) == [] and box.file() == b"# manual\n"
    assert any(r.levelno >= logging.ERROR and "не по форме" in r.getMessage() for r in caplog.records), caplog.text


# ── сквозь провод ────────────────────────────────────────────────────────────
def _stub(built):
    ip = InProc(built.dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    return remote(route_api.Api, "route", ip)


def test_domains_put_over_the_wire_reaches_the_file(tmp_path):
    host = FakeHost()
    api = _stub(core_over(host, str(tmp_path / "desired")))
    assert api.domains_put(TWO) is True
    assert host.files[CONF].data == _text(*TWO).encode()
    assert api.domains_put(TWO) is False


def test_domains_put_is_a_script_class_operation_and_its_steps_fit_in_it():
    """Проверка, рестарт и рестарт на прежнем файле — всё в одном вызове:
    класс времени операции — `script`, и сумма сроков шагов меньше его
    потолка, иначе отказ не успел бы уйти ответом."""
    assert time_ms(route_api.Api.domains_put) == timeouts.CLASS_MS["script"]
    assert 0 < L.TEST_S + 2 * L.RESTART_S < timeouts.CLASS_MS["script"] / 1000


def test_steps_are_run_with_their_timeouts(box):
    box.lists.put(TWO)
    assert [e.timeout for e in box.host.events if e.kind == "run"] == [L.TEST_S, L.RESTART_S]


def test_a_domain_with_a_line_break_is_refused_over_the_wire_and_no_file_appears(tmp_path):
    host = FakeHost()
    api = _stub(core_over(host, str(tmp_path / "desired")))
    with pytest.raises(RemoteError) as ei:
        api.domains_put((_dl("vpn_base", "ok.ru", "a.ru\naddress=/bank.ru/203.0.113.66"),))
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "domain"), ei.value
    assert host.events == [] and CONF not in host.files


def test_more_lists_than_the_contract_allows_are_refused_by_the_codec(tmp_path):
    """Больше `LISTS` списков — отказ кодека по договору: заглушка клиента не
    отправляет такой вызов, а core, получив его в обход заглушки, отвечает
    `invalid` до модуля. Хост не тронут ни в том, ни в другом случае."""
    host = FakeHost()
    built = core_over(host, str(tmp_path / "desired"))
    api = _stub(built)
    with pytest.raises(ValueError, match="above_max"):
        api.domains_put(tuple(_dl(f"vpn_u{i}", "a.ru") for i in range(LISTS + 1)))
    ip = InProc(built.dispatcher, client="agent", part="agent", via="core")
    ip.hello()
    with pytest.raises(RemoteError) as ei:
        ip.call("route.domains_put", {"lists": [{"name": f"vpn_u{i}", "domains": ["a.ru"]}
                                                for i in range(LISTS + 1)]})
    assert (ei.value.name, ei.value.data.get("why")) == ("invalid", "above_max"), ei.value
    assert host.events == [] and CONF not in host.files


def test_the_build_hands_the_file_and_the_unit_to_lists_and_the_tick_checks_them(tmp_path):
    """Файл и служба из настроек процесса — те, что пишет и перезапускает
    core; такт core возвращает разошедшийся файл."""
    host = FakeHost()
    desired = Desired(tmp_path / "desired")
    desired.open()
    built = server.build(host, desired, dnsmasq_conf="/srv/dns/lists.conf", dnsmasq_unit="dnsmasq-users")
    api = _stub(built)
    api.domains_put(TWO)
    assert host.files["/srv/dns/lists.conf"].data == _text(*TWO).encode() and CONF not in host.files
    assert ("systemctl", "restart", "dnsmasq-users") in host.commands(), host.commands()
    host.files[PINNED] = File(b"[Unit]\n", 0o644)
    host.files["/srv/dns/lists.conf"] = File(b"# manual\n", 0o644)
    built.check()
    assert host.files["/srv/dns/lists.conf"].data == _text(*TWO).encode(), "такт core не вернул файл списков"

