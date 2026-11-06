"""Конфиг списков резолвера: в него идут только строки «домен → наборы».

Домен из базы — не обязательно домен, прошедший проверку ввода: строки личных
списков приходят и с другой машины (реплика гостя, журнал резерва, слияние при
возврате). Рубежей три: сверка отдаёт держателю конфига только готовые домены
(`domain/routing.plain_domains` — негодное отсеивается молча, чтобы один
негодный домен не отказал всем спискам); сборщик core
(`core/route/lists.body_of`/`render`) негодное не отсеивает, а отвергает; запись
гостя (`infra/routing/feeds.write_dnsmasq_conf`) — строка не «комментарий /
пусто / nftset=…» не доходит ни до файла, ни до резолвера.

Цена ошибки: домен `a.ru/x\\naddress=/bank.ru/203.0.113.66` в базе — три
строки в конфиге резолвера, все проходят `dnsmasq --test`, и после рестарта
резолвер (root) подменяет адрес банка у всех пользователей сервера; через
`server=` уводит их запросы на чужой резолвер, через `pid-file=` или
`log-facility=` затирает файл хоста.
"""
from __future__ import annotations

import types

import pytest

from awgbot.core.route import lists as core_lists
from awgbot.core.route.model import DomainList
from awgbot.domain import routing
from awgbot.infra.routing import feeds
from awgbot.infra.routing.base import RoutingError
from awgbot.proto.errors import ApiError

pytestmark = pytest.mark.unit

REF = "4#inet#awg_bot_route#"


def _conf(*, base=(), personal=None) -> str:
    """Текст конфига так, как его получает резолвер: списки — тем, что отдаёт
    сверка (общий первым, личные по профилям, каждый через `plain_domains`),
    текст — сборщиком core."""
    lists = [DomainList("vpn_base", tuple(routing.plain_domains(base)))]
    lists += [DomainList(f"vpn_u{cid}", tuple(routing.plain_domains(d))) for cid, d in sorted((personal or {}).items())]
    return core_lists.render(core_lists.body_of(lists))


def _name(n: int) -> str:
    """Имя длиной ровно `n` знаков: метки по 63 и меньше, в конце `.ru`."""
    labels, left = [], n - 3
    while left > 0:
        size = min(63, left)
        labels.append("a" * size)
        left -= size + 1
    name = ".".join(labels) + ".ru"
    return name if len(name) == n else name[:-3] + "a.ru"[-(n - len(name) + 3):]


def _directives(text: str) -> list[str]:
    return [ln for ln in text.split("\n") if ln and not ln.startswith("#")]


BAD_DOMAINS = [
    pytest.param("a.ru/4#inet#t#s\naddress=/bank.ru/203.0.113.66\nnftset=/b.ru", id="newline-address"),
    pytest.param("a.ru/x\npid-file=/etc/x\n#", id="newline-pid-file"),
    pytest.param("a.ru\nserver=203.0.113.53", id="newline-server"),
    pytest.param("a.ru/x", id="slash"),
    pytest.param("a.ru#x", id="hash"),
    pytest.param("a ru.com", id="space"),
    pytest.param("localhost", id="one-label"),
    pytest.param("my_host.ru", id="underscore"),
    pytest.param("a" * 64 + ".ru", id="label-64"),
    pytest.param(_name(254), id="name-254"),
    pytest.param("-a.ru", id="leading-dash"),
    pytest.param("a.r\ru", id="carriage-return"),
]


@pytest.mark.parametrize("domain", BAD_DOMAINS)
@pytest.mark.parametrize("source", ["base", "personal"])
def test_a_domain_out_of_shape_never_reaches_the_resolver_config(domain, source):
    """Негодный домен из любого источника — общего списка или личного — в
    конфиг не идёт; соседний годный домен на месте, строк ровно столько,
    сколько годных доменов."""
    assert routing.plain_domains([domain, "ok.ru"]) == ["ok.ru"], "негодный домен прошёл первый рубеж"
    if source == "base":
        text = _conf(base=[domain, "ok.ru"])
        want = [f"nftset=/ok.ru/{REF}vpn_base"]
    else:
        text = _conf(personal={2: [domain, "ok.ru"]})
        want = [f"nftset=/ok.ru/{REF}vpn_u2"]
    assert _directives(text) == want, f"{domain!r} дошёл до конфига:\n{text}"
    for word in ("address=", "server=", "pid-file=", "203.0.113"):
        assert word not in text, f"в конфиге резолвера чужая директива ({word}):\n{text}"


def test_good_domains_of_both_sources_still_go_in_one_line_per_domain():
    """Законные домены проходят как прежде: регистр и точка в конце
    приводятся, общий и личный — одной строкой."""
    text = _conf(base=["Ozon.RU", "gosuslugi.ru"], personal={2: ["ozon.ru.", "xn--80ak6aa92e.com"], 5: ["lk.bank.ru"]})
    assert _directives(text) == [
        f"nftset=/gosuslugi.ru/{REF}vpn_base",
        f"nftset=/lk.bank.ru/{REF}vpn_u5",
        f"nftset=/ozon.ru/{REF}vpn_base,{REF}vpn_u2",
        f"nftset=/xn--80ak6aa92e.com/{REF}vpn_u2",
    ], text


@pytest.mark.parametrize("domain, want", [
    ("ok.ru", True), ("a-b.c-d.ru", True), ("xn--p1ai.xn--p1ai", True), ("a" * 63 + ".ru", True),
    (_name(253), True),                                           # 253 знака — предел
    ("a.ru\n", False), ("", False), ("ru", False), ("a..ru", False), ("a.ru.", False), ("A.ru", False),
    (_name(254), False),
    (None, False), (5, False),
])
def test_is_plain_is_the_ready_domain_form(domain, want):
    assert routing.is_plain(domain) is want, domain


@pytest.mark.parametrize("raw", ["a\n.ru", "sber\nbank.ru", "a.r\nu"])
def test_normalize_refuses_a_line_break_inside_a_label(raw):
    """`$` в шаблоне метки пропускал перевод строки в её конце: `a\\n.ru`
    проходил ввод доменом с переводом строки."""
    with pytest.raises(routing.DomainRejected):
        routing.normalize(raw)


def test_normalize_still_takes_what_people_paste():
    assert routing.normalize("https://www.Sberbank.ru/ru/person?x=1") == "sberbank.ru"
    assert routing.normalize("  lk.bank.ru.  ") == "lk.bank.ru"


@pytest.mark.parametrize("domain", BAD_DOMAINS)
def test_a_domain_out_of_shape_that_slipped_past_the_filter_is_refused_by_core(domain):
    """Второй рубеж: домен, который не отсеяли до core (вызов в обход сверки,
    правленый образ), core не пропускает — команда отвергается целиком,
    текста нет."""
    with pytest.raises(ApiError) as ei:
        core_lists.body_of([DomainList("vpn_base", (domain, "ok.ru"))])
    assert ei.value.name == "invalid", ei.value
    with pytest.raises(ValueError):
        core_lists.render([["vpn_base", [domain, "ok.ru"]]])


# ── запись: третий рубеж ─────────────────────────────────────────────────────
class _Resolver:
    """Проверка конфига и рестарт резолвера — подменены и считаются."""

    def __init__(self, monkeypatch):
        self.tests = 0
        self.restarts = 0
        monkeypatch.setattr(feeds.subprocess, "run", self._run)
        monkeypatch.setattr(feeds.systemd, "restart", self._restart)

    def _run(self, args, **kw):
        self.tests += 1
        return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    def _restart(self, unit, timeout=30):
        self.restarts += 1
        return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")


OLD = f"nftset=/old.ru/{REF}vpn_base\n"


@pytest.mark.parametrize("line", [
    "address=/bank.ru/203.0.113.66",
    "server=203.0.113.53",
    "server=/ru/203.0.113.53",
    "pid-file=/etc/shadow",
    "conf-file=/etc/awg-bot/env",
    "log-facility=/etc/passwd",
    f"nftset=/a.ru/{REF}vpn_base\r",
    f"nftset=/a.ru/{REF}vpn_base\rserver=1.2.3.4",
    f"nftset=/A.ru/{REF}vpn_base",
    f"nftset=/a.ru/{REF}vpn base",
    f"nftset=/a.ru/x/{REF}vpn_base",
    " # отступ",
])
def test_a_line_out_of_shape_is_refused_before_the_file_and_the_resolver(tmp_path, monkeypatch, line):
    """Строка не по форме — `RoutingError` с номером строки; файл прежний байт
    в байт, проверка и рестарт резолвера не запускались."""
    path = tmp_path / "lists.conf"
    path.write_text(OLD, encoding="utf-8")
    d = _Resolver(monkeypatch)
    text = f"# шапка\n\nnftset=/ok.ru/{REF}vpn_base\n{line}\n"
    with pytest.raises(RoutingError, match="строка 4 не по форме"):
        feeds.write_dnsmasq_conf(text, str(path))
    assert path.read_text(encoding="utf-8") == OLD, "файл резолвера тронут"
    assert (d.tests, d.restarts) == (0, 0), "резолвер проверял или перезапускался с чужой строкой"


def test_a_missing_file_stays_missing_on_refusal(tmp_path, monkeypatch):
    path = tmp_path / "lists.conf"
    _Resolver(monkeypatch)
    with pytest.raises(RoutingError):
        feeds.write_dnsmasq_conf("server=203.0.113.53\n", str(path))
    assert not path.exists()


def test_the_built_config_passes_the_writer(tmp_path, monkeypatch):
    """Всё, что собирает сборщик core (шапка, пустые строки, домены с
    несколькими наборами), запись гостя принимает: её рубеж не режет законный
    конфиг."""
    d = _Resolver(monkeypatch)
    text = _conf(base=["ozon.ru", "gosuslugi.ru"], personal={2: ["ozon.ru", "lk.bank.ru"], 17: ["a-b.xn--p1ai"]})
    path = tmp_path / "lists.conf"
    assert feeds.write_dnsmasq_conf(text, str(path)) is True
    assert path.read_text(encoding="utf-8") == text and d.restarts == 1
