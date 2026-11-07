"""Чистая логика условной маршрутизации: нормализация ввода и домены для конфига резолвера.

Тестируем то, что пользователь реально вставит в поле ввода, — URL из адресной
строки, кириллицу, мусор, — а не идеальные домены.
"""
import pytest

from awgbot.domain import routing

pytestmark = pytest.mark.unit


# ── normalize ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,expected", [
    ("sberbank.ru", "sberbank.ru"),
    ("  SberBank.RU  ", "sberbank.ru"),
    ("https://www.sberbank.ru/ru/person?x=1", "sberbank.ru"),
    ("http://tinkoff.ru", "tinkoff.ru"),
    ("www.ozon.ru", "ozon.ru"),
    ("ozon.ru.", "ozon.ru"),
    ("gosuslugi.ru:443", "gosuslugi.ru"),
    ("user:pass@lk.example.com", "lk.example.com"),
    ("mail.mos.ru/path/deep", "mail.mos.ru"),
    ("sub.domain.co.uk", "sub.domain.co.uk"),
    ("«vtb.ru»".replace("«", "").replace("»", ""), "vtb.ru"),
])
def test_normalize_accepts_real_world_input(raw, expected):
    assert routing.normalize(raw) == expected


def test_normalize_idn_to_punycode():
    """dnsmasq сравнивает домены байтами — кириллицу надо переводить в punycode."""
    assert routing.normalize("сбербанк.рф").startswith("xn--")
    assert routing.normalize("почта.рф").endswith(".xn--p1ai")


@pytest.mark.parametrize("raw", [
    "", "   ", "ru", "localhost",                      # без зоны
    "1.2.3.4", "192.168.1.1",                          # IP, а не домен
    "site.123",                                        # числовая зона
    "-bad.ru", "bad-.ru", "a..b.ru",                   # битые метки
    "имя_с_подчёркиванием.ru",
])
def test_normalize_rejects_garbage(raw):
    with pytest.raises(routing.DomainRejected):
        routing.normalize(raw)


def test_normalize_rejects_too_long():
    with pytest.raises(routing.DomainRejected):
        routing.normalize("a" * 250 + ".ru")


# ── денай-лист ───────────────────────────────────────────────────────────────

def test_is_denied_matches_suffix():
    """Запрет на домен закрывает и его поддомены — иначе mail.X проедет мимо."""
    deny = ["vpn.example.org", "imap.mail.ru"]
    assert routing.is_denied("vpn.example.org", deny)
    assert routing.is_denied("a.b.vpn.example.org", deny)
    assert not routing.is_denied("example.org", deny)      # родитель не запрещён
    assert not routing.is_denied("notvpn.example.org", deny)


# ── parse_batch ──────────────────────────────────────────────────────────────

def test_parse_batch_splits_and_reports_reasons():
    accepted, rejected = routing.parse_batch(
        "https://bank.com\nnetflix.com, мусор_тут", denylist=[])
    assert accepted == ["bank.com", "netflix.com"]
    assert "мусор_тут" in dict(rejected)


def test_parse_batch_dedupes_within_one_paste():
    accepted, rejected = routing.parse_batch(
        "bank.com www.bank.com https://bank.com/x", denylist=[])
    assert accepted == ["bank.com"]
    assert rejected == []


def test_parse_batch_honors_denylist():
    accepted, rejected = routing.parse_batch(
        "good.com bad.com", denylist=["bad.com"])
    assert accepted == ["good.com"]
    assert dict(rejected)["bad.com"] == "этот домен добавлять нельзя"


def test_parse_batch_empty_input():
    assert routing.parse_batch("", denylist=[]) == ([], [])


# ── plain_domains: что уходит держателю конфига резолвера ────────────────────
# Текст конфига («домен → наборы») собирает core (tests/unit/test_core_route_lists.py);
# отсюда уходят только готовые домены каждого списка.

def test_plain_domains_folds_case_and_trailing_dot_into_one_domain():
    """Резолвер применяет для домена ТОЛЬКО ОДНУ директиву. Разойдись регистр
    или точка в конце между общим списком и личным — core получил бы два
    разных домена, вышли бы две директивы, и часть наборов молча потеряла бы
    его. Поэтому домен приводится здесь, до core."""
    assert routing.plain_domains(["Example.COM", "example.com.", " example.com "]) == ["example.com"]


def test_plain_domains_is_sorted_and_without_repeats():
    """Тот же список в другом порядке — тот же результат: иначе каждая сверка
    выглядела бы для core новым образом и роняла кэш имён рестартом."""
    a = routing.plain_domains(["b.com", "a.com", "b.com"])
    assert a == ["a.com", "b.com"] == routing.plain_domains(["a.com", "b.com"])


def test_plain_domains_of_nothing_is_empty():
    assert routing.plain_domains([]) == []
    assert routing.plain_domains(None) == []
    assert routing.plain_domains(["", None, "  "]) == []


# ── parse_domain_list ────────────────────────────────────────────────────────

def test_parse_domain_list_skips_what_is_not_a_domain():
    """Источник отдал страницу провайдера, адреса, служебные имена — мимо
    конфига, без исключения: прежде отказ домена срывал обновление списков
    целиком (и такт монитора за ним), и транзит жил на устаревшем списке."""
    text = "\n".join(["<html>", "<body>заглушка провайдера</body>", "1.2.3.4", "localhost", "", "   ",
                      "# комментарий", "nftset=/a.ru/4#inet#t#s", "ipset=/b.ru/vpn_domains", "c.ru",
                      "ipset=/1.2.3.4/x", "nftset=//x", "WWW.D.RU.", "a.ru"])
    assert routing.parse_domain_list(text) == ["a.ru", "b.ru", "c.ru", "d.ru"]


def test_parse_domain_list_of_nothing_is_empty():
    assert routing.parse_domain_list("") == []
    assert routing.parse_domain_list(None) == []


# ── имена наборов — константы, не настройка ──────────────────────────────────

def test_set_names_are_constants_not_yaml():
    """Имена наборов и цепочек НЕ должны читаться из conf.

    Боевой app.yaml при обновлении не мигрирует — seed_conf копирует только
    отсутствующие файлы целиком. Поэтому однажды прописанное имя переживает смену
    схемы, и бот начинает искать набор, которого больше никто не создаёт:
    инфраструктура исправна, а функция молча не работает. Ровно это и случилось
    при переходе ru_base → vpn_base.
    """
    import pathlib
    from awgbot.common import config

    src = pathlib.Path(config.__file__).read_text(encoding="utf-8")
    for key in ("set_base", "set_user_prefix", "set_src_prefix",
                '"chain"', '"nat_chain"'):
        assert f'_rt.get({key}' not in src, f"{key} снова читается из yaml"

    assert config.ROUTING_SET_USER_PREFIX == "vpn_u"
    assert config.ROUTING_CHAIN == "AWGBOT_RT"
    from awgbot.infra import routing as infra_routing
    assert (infra_routing.base_set(), infra_routing.src_all()) == ("vpn_base", "rt_src"), \
        "общие наборы транзита переименованы: резолвер и правила разошлись бы с прежними"


# ── живость шлюза меряется проходимостью, а не состоянием туннеля ────────────

def test_probe_reports_no_path_when_tunnel_is_up_but_internet_is_not(monkeypatch):
    """Худший случай: шлюз отвечает, а интернета за ним нет. Проверка по
    возрасту хендшейка считала бы такой шлюз живым и продолжала слать в него
    трафик — пользователь оставался без интернета насовсем."""
    from awgbot.infra import routing
    from awgbot.common import config
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awggw")
    monkeypatch.setattr(routing.policy, "ensure_policy", lambda: None)
    monkeypatch.setattr(routing.probes, "_tcp_probe", lambda h, p, t, mark=None: False)
    monkeypatch.setattr(routing.probes, "link_handshake_age", lambda iface="": 30)   # туннель жив
    assert routing.probe_gateway("77.88.8.8") == routing.PROBE_NO_PATH


def test_probe_reports_down_when_gateway_is_silent(monkeypatch):
    from awgbot.infra import routing
    from awgbot.common import config
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awggw")
    monkeypatch.setattr(routing.policy, "ensure_policy", lambda: None)
    monkeypatch.setattr(routing.probes, "_tcp_probe", lambda h, p, t, mark=None: False)
    monkeypatch.setattr(routing.probes, "link_handshake_age", lambda iface="": None)  # туннеля нет
    assert routing.probe_gateway("77.88.8.8") == routing.PROBE_DOWN


def test_probe_retries_absorb_a_lost_packet(monkeypatch):
    """Потери гасим повторами ВНУТРИ замера: одиночный потерянный пакет — шум,
    а не отвал, и растягивать из-за него решение на минуты незачем."""
    from awgbot.infra import routing
    from awgbot.common import config
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awggw")
    monkeypatch.setattr(routing.policy, "ensure_policy", lambda: None)
    calls = []

    def flaky(host, port, timeout, mark=None):
        calls.append(host)
        return len(calls) >= 2          # первая попытка потеряна, вторая дошла

    monkeypatch.setattr(routing.probes, "_tcp_probe", flaky)
    assert routing.probe_gateway("77.88.8.8") == routing.PROBE_OK


def test_probe_targets_are_tried_in_parallel(monkeypatch, core_inproc):
    """Цели независимы: последовательный обход в худшем случае держал поток
    2 × N × 4 с. Одна попытка — один вопрос исполнителю со всеми целями, а он
    ходит ко всем разом: первый успех — ответ."""
    import threading
    from awgbot.infra import routing
    from awgbot.common import config
    from awgbot.core.route import probe as core_probe
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awglink")
    monkeypatch.setattr(config, "GUEST", False)
    seen = []
    gate = threading.Event()                       # «медленная» цель висит, пока тест не отпустит

    def slow(h, p, t, mark):
        seen.append((h, threading.get_ident()))
        if h == "slow":
            gate.wait(5)
        return 5 if h == "fast" else None
    monkeypatch.setattr(core_probe, "tcp_probe", slow)
    try:
        assert routing.probe_gateway(["slow", "fast"], attempts=1) == routing.PROBE_OK
        assert not gate.is_set(), "ждали медленную цель, хотя быстрая уже ответила"
        assert len({tid for _, tid in seen}) == 2, "цели ходили в одном потоке — последовательно"
        assert core_inproc.calls == ["route.probe"], f"цели спрошены не одним вопросом: {core_inproc.calls}"
    finally:
        gate.set()


# ── диагностика тракта ───────────────────────────────────────────────────────

def test_doctor_names_the_machine_to_fix(monkeypatch):
    """Отказы фичи выглядят одинаково, а чинятся в разных местах и на разных
    машинах. Доктор обязан различать «линк не поднят» и «шлюз есть, интернета за
    ним нет»: во втором случае идти на линк бесполезно."""
    from awgbot.runtime import routing_doctor as doc
    from awgbot.infra import routing
    from awgbot.common import config
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awggw")
    monkeypatch.setattr(routing.selfcheck, "self_check", lambda force=False: (True, "ок"))
    monkeypatch.setattr(routing.probes, "link_handshake_age", lambda: 12)
    monkeypatch.setattr(routing.probes, "link_peer_address", lambda: "10.99.0.1")
    monkeypatch.setattr(routing.policy, "table_route", lambda: "default dev awggw")
    monkeypatch.setattr(routing.policy, "rule_present", lambda: True)
    monkeypatch.setattr(routing.policy, "hook_present", lambda: True)
    monkeypatch.setattr(routing.probes, "probe_source", lambda: "10.99.99.1")
    monkeypatch.setattr(routing.policy, "mss_clamp_present", lambda: True)
    monkeypatch.setattr(routing.sets, "list_sets", lambda: ["vpn_u2"])
    monkeypatch.setattr(routing.policy, "set_count", lambda n: 219)

    monkeypatch.setattr(routing.probes, "probe_gateway", lambda t, *a, **k: routing.PROBE_NO_PATH)
    text = " ".join(t + " " + d for _, t, d in doc._probe_layers())
    assert "интернета за ним нет" in text
    # адрес источника обязан быть назван: чаще всего отказ именно в том, что
    # шлюз его не маскарадит, а снаружи это неотличимо от «нет интернета»
    assert "10.99.99.1" in text

    monkeypatch.setattr(routing.probes, "probe_gateway", lambda t, *a, **k: routing.PROBE_DOWN)
    text = " ".join(t + " " + d for _, t, d in doc._probe_layers())
    assert "ЛИНК" in text


def _doctor(monkeypatch, sets, counts):
    """Доктор над исправным трактом: все слои ок, кроме наборов."""
    from awgbot.runtime import routing_doctor as doc
    from awgbot.infra import routing
    from awgbot.common import config
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awggw")
    monkeypatch.setattr(routing.selfcheck, "self_check", lambda force=False: (True, "ок"))
    monkeypatch.setattr(routing.probes, "link_handshake_age", lambda: 12)
    monkeypatch.setattr(routing.probes, "link_peer_address", lambda: "10.99.0.1")
    monkeypatch.setattr(routing.probes, "probe_gateway", lambda t, *a, **k: routing.PROBE_OK)
    monkeypatch.setattr(routing.policy, "table_route", lambda: "default dev awggw")
    monkeypatch.setattr(routing.policy, "rule_present", lambda: True)
    monkeypatch.setattr(routing.policy, "hook_present", lambda: True)
    monkeypatch.setattr(routing.probes, "probe_source", lambda: "10.99.99.1")
    monkeypatch.setattr(routing.policy, "mss_clamp_present", lambda: True)
    monkeypatch.setattr(routing.sets, "list_sets", lambda: list(sets))
    monkeypatch.setattr(routing.policy, "set_count", lambda n: counts.get(n, 0))
    return [row for row in doc._probe_layers() if row[1].startswith("Набор")], doc


def test_doctor_warns_about_an_empty_set_with_the_right_reason(monkeypatch):
    """Пустой набор назначений — предупреждение, а не сбой: правило метит то,
    что В НАБОРЕ, значит из пустого следует «по нему на шлюз не идёт ничего»
    (резолвер ещё не отвечал или не может писать в набор). Прежний текст
    («уйдёт ВСЁ») описывал упразднённую модель и отправлял чинить не то."""
    rows, doc = _doctor(monkeypatch, ["vpn_base", "rt_src", "vpn_u2", "rt_src_u2"], {"vpn_base": 0, "vpn_u2": 5})
    assert [(m, t) for m, t, _d in rows] == [(doc._WARN, "Набор vpn_base: 0 записей"),
                                              (doc._OK, "Набор vpn_u2: 5 записей")], rows
    assert "не идёт ничего" in rows[0][2] and "ВСЁ" not in rows[0][2], rows[0][2]
    assert doc._BAD not in [m for m, _t, _d in rows]


def test_doctor_lists_the_common_set_and_the_personal_ones_only(monkeypatch):
    """В разделе наборов — набор общего списка и личные наборы назначений;
    наборы устройств и чужие похожие имена — не наборы назначений, их счёт
    «записей» ничего не говорит о резолвере."""
    rows, doc = _doctor(monkeypatch, ["rt_src", "rt_src_u2", "vpn_u2", "vpn_base", "vpn_u", "vpn_ux"],
                        {"vpn_base": 7, "vpn_u2": 1})
    assert [t for _m, t, _d in rows] == ["Набор vpn_base: 7 записей", "Набор vpn_u2: 1 записей"], rows


def test_doctor_warns_when_the_common_set_is_missing(monkeypatch):
    rows, doc = _doctor(monkeypatch, [], {})
    assert [(m, t) for m, t, _d in rows] == [(doc._WARN, "Набора общего списка (vpn_base) нет")], rows


def test_doctor_flags_missing_mss_clamp(monkeypatch):
    """Без клампа отказ выглядит обманчиво: пинг и DNS ходят (пакеты мелкие), а
    страницы не грузятся. Такое надо называть прямо, иначе ищут не там."""
    from awgbot.runtime import routing_doctor as doc
    from awgbot.infra import routing
    from awgbot.common import config
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awggw")
    monkeypatch.setattr(routing.selfcheck, "self_check", lambda force=False: (True, "ок"))
    monkeypatch.setattr(routing.probes, "link_handshake_age", lambda: 12)
    monkeypatch.setattr(routing.probes, "link_peer_address", lambda: "10.99.0.1")
    monkeypatch.setattr(routing.probes, "probe_gateway", lambda t, *a, **k: routing.PROBE_OK)
    monkeypatch.setattr(routing.policy, "table_route", lambda: "default dev awggw")
    monkeypatch.setattr(routing.policy, "rule_present", lambda: True)
    monkeypatch.setattr(routing.policy, "hook_present", lambda: True)
    monkeypatch.setattr(routing.probes, "probe_source", lambda: "10.99.99.1")
    monkeypatch.setattr(routing.policy, "mss_clamp_present", lambda: False)
    monkeypatch.setattr(routing.sets, "list_sets", lambda: ["vpn_u2"])
    monkeypatch.setattr(routing.policy, "set_count", lambda n: 219)
    text = " ".join(t + " " + d for _, t, d in doc._probe_layers())
    assert "страницы не грузятся" in text


def test_probe_does_not_repair_what_it_measures(monkeypatch):
    """Зонд обязан только мерить. Пока он сам доводил обвязку, диагностика
    рапортовала «ip rule есть» ровно потому, что зонд его только что создал, —
    отсутствие правила не обнаруживалось никогда."""
    from awgbot.infra import routing
    from awgbot.common import config
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awggw")
    touched = []
    monkeypatch.setattr(routing.policy, "ensure_policy", lambda: touched.append(1))
    monkeypatch.setattr(routing.probes, "_tcp_probe", lambda h, p, t, mark=None: True)
    routing.probe_gateway("77.88.8.8")
    assert not touched, "зонд починил обвязку вместо того, чтобы её измерить"


def test_doctor_does_not_blame_the_gateway_for_a_missing_rule(monkeypatch):
    """Без маршрута и правила зонд не доходит даже до шлюза — его вердикт не про
    шлюз. Назвать это отказом шлюза значило бы отправить чинить не туда."""
    from awgbot.runtime import routing_doctor as doc
    from awgbot.infra import routing
    from awgbot.common import config
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awggw")
    monkeypatch.setattr(routing.selfcheck, "self_check", lambda force=False: (True, "ок"))
    monkeypatch.setattr(routing.probes, "link_handshake_age", lambda: 12)
    monkeypatch.setattr(routing.probes, "link_peer_address", lambda: "10.99.0.1")
    monkeypatch.setattr(routing.policy, "table_route", lambda: None)      # обвязки нет
    monkeypatch.setattr(routing.policy, "rule_present", lambda: False)
    monkeypatch.setattr(routing.policy, "mss_clamp_present", lambda: True)
    monkeypatch.setattr(routing.policy, "hook_present", lambda: True)
    monkeypatch.setattr(routing.probes, "probe_gateway", lambda t, *a, **k: routing.PROBE_DOWN)
    monkeypatch.setattr(routing.sets, "list_sets", lambda: [])
    text = " ".join(t + " " + d for _, t, d in doc._probe_layers())
    assert "не проверена" in text
    assert "Чинить ЛИНК" not in text, "обвинили линк, хотя зонд до него не дошёл"


def test_fwmark_rule_is_masked_like_the_mark_itself(monkeypatch, core_inproc):
    """Метим маскированно (бит под маской) — правило выбора таблицы
    обязано сверять так же («0x1/0x1»). Без маски правило требует точного
    равенства, и чужой бит в fwmark (tc) увёл бы трафик мимо таблицы."""
    from awgbot.common import config
    from awgbot.infra import routing
    monkeypatch.setattr(config, "GUEST", False)
    routing.marking.ensure_rule()
    m = f"0x{config.ROUTING_FWMARK:x}"
    adds = [c for c in core_inproc.host.commands() if c[:3] == ("ip", "rule", "add")]
    assert adds == [("ip", "rule", "add", "fwmark", f"{m}/{m}", "lookup", str(config.ROUTING_TABLE))], adds
    assert core_inproc.route.rule_lines() == [(f"{m}/{m}", str(config.ROUTING_TABLE))]


def test_probe_timeout_stays_tight():
    """Таймаут зонда — не место для компенсации медленного шлюза. Раздуть его
    значит перестать замечать деградацию: путь через два туннеля к публичному
    DNS обязан отвечать за доли секунды, а секунды на нём — уже симптом
    (обычно туннель на шлюзе считается в userspace, а не ядром)."""
    import inspect
    from awgbot.infra import routing
    default = inspect.signature(routing.probe_gateway).parameters["timeout"].default
    assert default <= 5.0, (
        f"таймаут {default} с маскирует медленный шлюз вместо того, чтобы его показать")


def test_subdomain_contract_holds_both_ways():
    """Контракт для пользователя: дал корень — забрал всё под ним, дал поддомен —
    забрал только его ветку.

    Обеспечивает его dnsmasq (`--ipset`: «Domains and subdomains are matched in
    the same way as --address», сопоставление по целым меткам), а наше дело —
    не сломать его нормализацией: свернёшь `lk.bank.ru` до `bank.ru` — заберёшь
    у человека лишнее, оставишь `www.` — отдашь ему один поддомен вместо сайта.
    """
    from awgbot.domain.routing import normalize
    assert normalize("lk.bank.ru") == "lk.bank.ru"
    assert normalize("https://online.sberbank.ru/CSAFront/index.do") == "online.sberbank.ru"
    assert normalize("api.market.yandex.ru") == "api.market.yandex.ru"
    # www — исторический алиас самого сайта, а не отдельный поддомен
    assert normalize("https://www.ozon.ru/product/123") == "ozon.ru"


def test_real_lan_routes_are_gone_and_so_is_their_cleanup():
    """Маршрутов настоящих локальных подсетей в линк больше нет — сеть шлюза
    видна по адресам в туннеле (таблица awg_lan_map); разовая уборка
    маршрутов 3.2.x снята со сдвигом минимума на 3.3.0."""
    from awgbot.common import config
    from awgbot.infra import routing
    assert not hasattr(config, "ROUTING_LAN_SUBNETS"), "чтение routing.lan_subnets из conf снято"
    assert not hasattr(routing.marking, "ensure_lan_routes"), "маршруты настоящих подсетей сняты"
    assert not hasattr(routing, "drop_lan_routes") and not hasattr(routing.marking, "drop_lan_routes")


def test_ping_peer_takes_the_median_and_survives_loss(monkeypatch, core_inproc):
    """«Пинг до шлюза»: ICMP по линку на адрес шлюза, медиана; потерянные
    ответы не считаются, полный отказ — None. Пинг шлёт core (ICMP требует прав)."""
    from awgbot.common import config
    from awgbot.core.os.host import Done
    from awgbot.infra import routing
    monkeypatch.setattr(config, "GUEST", False)
    monkeypatch.setattr(routing.probes, "link_peer_address", lambda iface="": "10.99.99.2")
    out = ("64 bytes from 10.99.99.2: icmp_seq=1 ttl=64 time=41.2 ms\n"
           "64 bytes from 10.99.99.2: icmp_seq=3 ttl=64 time=45.9 ms\n"
           "64 bytes from 10.99.99.2: icmp_seq=2 ttl=64 time=1200.0 ms\n")
    core_inproc.host.on(("ping",), Done(1, out, ""))
    assert routing.ping_peer("awglink2") == 46
    core_inproc.host.on(("ping",), Done(1, "", ""))
    assert routing.ping_peer("awglink2") is None
    monkeypatch.setattr(routing.probes, "link_peer_address", lambda iface="": None)
    n = len(core_inproc.host.commands())
    assert routing.ping_peer("awglink2") is None
    assert core_inproc.host.commands()[n:] == [], "без адреса шлюза — всё равно пинг"


def test_external_ip_comes_from_the_link_peer_endpoint(monkeypatch, core_inproc):
    """Внешний адрес шлюза — эндпоинт пира линка со слов ядра (пиры интерфейса
    у core): ВПС видит его с каждым хендшейком, сторонние сервисы «мой IP» не нужны."""
    from awgbot.common import config
    from awgbot.infra import routing
    from tests.corekit import wgkey
    monkeypatch.setattr(config, "GUEST", False)
    peer = wgkey("DUMMYGW")
    aw = core_inproc.awg().put("awglink2", "[Interface]\nPrivateKey = DUMMY-PRIV=\nAddress = 10.99.99.5/30\n\n"
                                           f"[Peer]\nPublicKey = {peer}\nAllowedIPs = 0.0.0.0/0\n")
    aw.live[peer] = ("203.0.113.10:51820", 1758000000, 10, 20)
    assert routing.link_peer_endpoint("awglink2") == "203.0.113.10"
    del aw.live[peer]                                       # хендшейка ещё не было: эндпоинта нет
    assert routing.link_peer_endpoint("awglink2") is None


def test_ensure_policy_with_slots_sets_each_slot_policy(monkeypatch, core_inproc):
    """Регресс 3.1.0.19: после разбиения infra/routing на пакет параметр slots
    затенил одноимённый модуль, и такт живости падал каждые 30 с на «'list'
    object has no attribute 'ensure_slot_policy'» — окно замеров не наполнялось,
    резерв навсегда «проверяется». Сюда — настоящая функция со списком слотов;
    у каждого слота в ядре — его таблица с маршрутом и его правило."""
    from awgbot.common import config
    from awgbot.infra import routing
    monkeypatch.setattr(config, "GUEST", False)
    monkeypatch.setattr(routing.policy, "ensure_mss_clamp", lambda iface="": None)
    kernel = core_inproc.route
    kernel.links.add("awglink2")
    routing.ensure_policy("awglink", slots=[(1, "awglink"), (2, "awglink2")])
    assert kernel.route_dev(routing.slot_table(1)) == "awglink"
    assert kernel.route_dev(routing.slot_table(2)) == "awglink2"
    for sid in (1, 2):
        m = f"0x{routing.slot_mark(sid):x}"
        assert (f"{m}/{m}", str(routing.slot_table(sid))) in kernel.rule_lines(), (sid, kernel.ip_rules)
    replaced = [c for c in core_inproc.host.commands() if c[:3] == ("ip", "route", "replace")]
    assert all("table" in c for c in replaced), "маршрутов настоящих подсетей в основной таблице нет"


def test_a_down_active_link_still_leaves_the_other_slots_their_tables(monkeypatch, core_inproc):
    """Линк активного слота лежит — маршрут таблицы фичи не ставится; таблицы
    и правила остальных слотов всё равно утверждаются (на них держатся адреса в
    туннеле их сетей), а отказ — одной ошибкой в конце."""
    from awgbot.common import config
    from awgbot.infra import routing
    monkeypatch.setattr(config, "GUEST", False)
    monkeypatch.setattr(routing.policy, "ensure_mss_clamp", lambda iface="": None)
    kernel = core_inproc.route
    kernel.links.discard("awglink")
    kernel.links.add("awglink2")
    with pytest.raises(routing.RoutingError, match="awglink"):
        routing.ensure_policy("awglink", slots=[(1, "awglink"), (2, "awglink2")])
    assert kernel.route_dev(config.ROUTING_TABLE) is None
    assert kernel.route_dev(routing.slot_table(2)) == "awglink2", "таблица слота 2 без маршрута"
    m = f"0x{routing.slot_mark(2):x}"
    assert (f"{m}/{m}", str(routing.slot_table(2))) in kernel.rule_lines(), "правило слота 2 не поставлено"
    f = f"0x{config.ROUTING_FWMARK:x}"
    assert (f"{f}/{f}", str(config.ROUTING_TABLE)) in kernel.rule_lines(), "правило фичи не поставлено"
