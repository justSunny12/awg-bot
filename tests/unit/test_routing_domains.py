"""Чистая логика условной маршрутизации: нормализация ввода и генерация конфига.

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


# ── build_dnsmasq_conf ───────────────────────────────────────────────────────

def _ref(name):
    """Ссылка на набор таблицы транзита в директиве резолвера."""
    from awgbot.infra.routing import set_ref
    return set_ref(name)


def _conf(base=(), personal=None):
    from awgbot.infra.routing import set_ref
    return routing.build_dnsmasq_conf(base_domains=list(base), domains_by_client=personal or {},
                                      base_set="vpn_base", set_user_prefix="vpn_u", set_ref=set_ref)


def _directives(conf):
    return [line for line in conf.splitlines() if line and not line.startswith("#")]


def test_conf_puts_base_into_the_common_set_and_personal_into_its_own():
    """Общий список — в общий набор (по нему метится трафик всех включённых),
    личный домен — в набор добавившего: у остальных он мимо шлюза."""
    out = _conf(["blocked.com"], {2: ["example.com"]})
    assert _directives(out) == [f"nftset=/blocked.com/{_ref('vpn_base')}",
                                f"nftset=/example.com/{_ref('vpn_u2')}"], out


def test_nftset_reference_names_the_family_the_table_and_the_set():
    """Резолвер пишет в набор nftables по ссылке «семейство#таблица#набор» с
    видом адресов впереди; набор без таблицы транзита в ссылке он искал бы не
    там — и не нашёл: наученного не было бы вовсе, конфиг при этом принят."""
    assert _ref("vpn_base") == "4#inet#awg_bot_route#vpn_base"
    assert _directives(_conf(["a.ru"])) == ["nftset=/a.ru/4#inet#awg_bot_route#vpn_base"]
    assert "ipset=" not in _conf(["a.ru"], {2: ["b.ru"]}), "директива прежнего вида"


def test_conf_domain_in_both_lists_gets_single_directive():
    """Домен и в общем, и в личном списке — ОДНА директива с обоими наборами,
    общий первым, без повторов. Резолвер применяет для домена только одну
    директиву: две разных — и домен попал бы лишь в один набор, а добавивший
    его себе ломал бы маршрутизацию остальным."""
    out = _conf(["example.com"], {2: ["example.com", "EXAMPLE.com."], 7: ["example.com"]})
    lines = [line for line in _directives(out) if "example.com" in line]
    assert lines == [f"nftset=/example.com/{_ref('vpn_base')},{_ref('vpn_u2')},{_ref('vpn_u7')}"], lines


def test_conf_without_domains_is_empty():
    """Ни общего списка, ни личных — директив нет."""
    assert _directives(_conf()) == []
    assert _directives(_conf([], {2: []})) == []


def test_conf_is_deterministic():
    """Один и тот же вход → байт-в-байт тот же файл: иначе каждая реконсиляция
    выглядела бы как изменение и дёргала рестарт dnsmasq."""
    a = _conf(["b.com", "a.com"], {7: ["z.com"], 3: ["c.com"]})
    b = _conf(["a.com", "b.com"], {3: ["c.com"], 7: ["z.com"]})
    assert a == b


# Резолвер отвергает конфиг ЦЕЛИКОМ, если строка длиннее ~1024 байт: DNS лежит
# у всех пользователей, а не у одного профиля.
LINE_MAX = 1024


def test_a_common_domain_line_does_not_grow_with_the_number_of_profiles():
    """Сторож предела длины строки: 200 профилей с личными списками и 500
    общих доменов — ни одна строка общего домена не длиннее предела и не
    длиннее, чем при одном профиле. Прежняя раскладка (набор каждому профилю,
    все — в строке общего домена) упиралась в предел на нескольких десятках
    профилей."""
    base = [f"site{i}.ru" for i in range(500)]
    personal = {cid: [f"own{cid}-{j}.ru" for j in range(3)] for cid in range(1, 201)}
    many = _directives(_conf(base, personal))
    one = _directives(_conf(base, {1: personal[1]}))
    common = [line for line in many if line.split("/")[1] in set(base)]
    assert len(common) == 500
    assert max(len(line.encode()) for line in many) <= LINE_MAX, max(many, key=len)
    assert max(len(line) for line in common) == max(len(line) for line in one if line.split("/")[1] in set(base)), \
        "строка общего домена растёт с числом профилей"


def test_a_personal_domain_line_grows_only_with_those_who_added_it():
    """Личный домен, добавленный N профилями, несёт N ссылок — не больше: число
    прочих профилей в его строку не входит."""
    for n in (1, 5, 40):
        personal = {cid: ["shared.ru"] for cid in range(1, n + 1)}
        personal.update({cid: [f"own{cid}.ru"] for cid in range(1000, 1200)})
        line = next(line for line in _directives(_conf(["gosuslugi.ru"], personal)) if "/shared.ru/" in line)
        refs = line.split("/")[2].split(",")
        assert refs == [_ref(f"vpn_u{cid}") for cid in range(1, n + 1)], (n, refs)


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


def test_probe_targets_are_tried_in_parallel(monkeypatch):
    """Цели независимы: последовательный обход в худшем случае держал поток
    2 × N × 4 с. Одна попытка ходит ко всем разом, первый успех — ответ."""
    import threading
    from awgbot.infra import routing
    from awgbot.common import config
    monkeypatch.setattr(config, "ROUTING_GW_INTERFACE", "awglink")
    seen = []
    gate = threading.Event()                       # «медленная» цель висит, пока тест не отпустит

    def slow(h, p, t, mark=None):
        seen.append((h, threading.get_ident()))
        if h == "slow":
            gate.wait(5)
        return h == "fast"
    monkeypatch.setattr(routing.probes, "_tcp_probe", slow)
    try:
        assert routing.probe_gateway(["slow", "fast"], attempts=1) == routing.PROBE_OK
        assert not gate.is_set(), "ждали медленную цель, хотя быстрая уже ответила"
        assert len({tid for _, tid in seen}) == 2, "цели ходили в одном потоке — последовательно"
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


def test_fwmark_rule_is_masked_like_the_mark_itself():
    """Метим маскированно (--set-xmark 0x1/0x1) — сверять обязаны так же. Без
    маски правило требует точного равенства, и чужой бит в fwmark (tc)
    увёл бы трафик мимо таблицы."""
    from awgbot.infra import routing
    assert "/" in routing._RULE[1], routing._RULE
    assert routing._RULE[1] == routing._MARK


def test_one_directive_per_domain_regardless_of_case():
    """Резолвер применяет для домена ТОЛЬКО ОДНУ директиву. Разойдись регистр
    между общим списком и личным — вышли бы две директивы на один домен, и
    часть наборов молча потеряла бы его."""
    directives = _directives(_conf(["example.com"], {7: ["Example.COM", "example.com."]}))
    assert directives == [f"nftset=/example.com/{_ref('vpn_base')},{_ref('vpn_u7')}"], directives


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


def test_generated_conf_explains_the_current_model():
    """Шапка сгенерированного файла читается человеком, полезшим в /etc/dnsmasq.d/.

    То есть ровно тем, кого нельзя вводить в заблуждение. После разворота логики
    там оставалось описание упразднённой модели: «домены, которым нужен
    ЗАРУБЕЖНЫЙ адрес… чего в наборе нет — уходит на шлюз» — противоположное
    правде.
    """
    from awgbot.domain.routing import build_dnsmasq_conf
    conf = build_dnsmasq_conf(base_domains=["gosuslugi.ru"], domains_by_client={},
                              base_set="vpn_base", set_user_prefix="vpn_u")
    head = "\n".join(l for l in conf.splitlines() if l.startswith("#"))
    assert "РОССИЙСКИЙ адрес" in head
    assert "ЗАРУБЕЖНЫЙ" not in head, "описание упразднённой модели"
    assert "Чего в наборе нет" not in head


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


def test_ping_peer_takes_the_median_and_survives_loss(monkeypatch):
    """«Пинг до шлюза»: ICMP по линку на адрес шлюза, медиана; потерянные
    ответы не считаются, полный отказ — None."""
    import subprocess
    from awgbot.infra import routing
    monkeypatch.setattr(routing.probes, "link_peer_address", lambda iface="": "10.99.99.2")
    out = (b"64 bytes from 10.99.99.2: icmp_seq=1 ttl=64 time=41.2 ms\n"
           b"64 bytes from 10.99.99.2: icmp_seq=3 ttl=64 time=45.9 ms\n"
           b"64 bytes from 10.99.99.2: icmp_seq=2 ttl=64 time=1200.0 ms\n")
    monkeypatch.setattr(routing.base, "_host", lambda argv, **k: subprocess.CompletedProcess(argv, 1, out, b""))
    assert routing.ping_peer("awglink2") == 46
    monkeypatch.setattr(routing.base, "_host", lambda argv, **k: subprocess.CompletedProcess(argv, 1, b"", b""))
    assert routing.ping_peer("awglink2") is None
    monkeypatch.setattr(routing.probes, "link_peer_address", lambda iface="": None)
    assert routing.ping_peer("awglink2") is None


def test_external_ip_comes_from_the_link_peer_endpoint(monkeypatch):
    """Внешний адрес шлюза — эндпоинт пира линка из `awg show dump`: ВПС видит
    его с каждым хендшейком, сторонние сервисы «мой IP» не нужны."""
    import subprocess
    from awgbot.infra import routing
    dump = ("priv\tpub\t443\toff\n"
            "PEER=\tPSK=\t203.0.113.10:51820\t0.0.0.0/0\t1758000000\t10\t20\t25\n")
    monkeypatch.setattr(routing.base, "_host", lambda argv, **k: subprocess.CompletedProcess(argv, 0, dump.encode(), b""))
    assert routing.link_peer_endpoint("awglink2") == "203.0.113.10"
    none = "priv\tpub\t443\toff\nPEER=\tPSK=\t(none)\t0.0.0.0/0\t0\t0\t0\t25\n"
    monkeypatch.setattr(routing.base, "_host", lambda argv, **k: subprocess.CompletedProcess(argv, 0, none.encode(), b""))
    assert routing.link_peer_endpoint("awglink2") is None


def test_ensure_policy_with_slots_sets_each_slot_policy(monkeypatch):
    """Регресс 3.1.0.19: после разбиения infra/routing на пакет параметр slots
    затенил одноимённый модуль, и такт живости падал каждые 30 с на «'list'
    object has no attribute 'ensure_slot_policy'» — окно замеров не наполнялось,
    резерв навсегда «проверяется». Сюда — настоящая функция со списком слотов."""
    from awgbot.infra import routing
    calls = []

    class _Proc:
        stdout = b""

    monkeypatch.setattr(routing.base, "_host", lambda args, **kw: calls.append(list(args)) or _Proc())
    monkeypatch.setattr(routing.base, "_host_ok", lambda args: False)
    monkeypatch.setattr(routing.marking, "_rule_present", lambda: True)
    monkeypatch.setattr(routing.marking, "ensure_route", lambda iface="": None)
    monkeypatch.setattr(routing.policy, "ensure_mss_clamp", lambda iface="": None)
    routing.ensure_policy("awglink", slots=[(1, "awglink"), (2, "awglink2")])
    tables = [a[a.index("table") + 1] for a in calls if a[:3] == ["ip", "route", "replace"] and "table" in a]
    assert tables == [str(routing.slot_table(1)), str(routing.slot_table(2))], calls
    assert not [a for a in calls if a[:3] == ["ip", "route", "replace"] and "table" not in a], \
        "маршрутов настоящих подсетей в основной таблице нет"


def test_a_down_active_link_still_leaves_the_other_slots_their_tables(monkeypatch):
    """Линк активного слота лежит — маршрут таблицы фичи не ставится; таблицы
    и правила остальных слотов всё равно утверждаются (на них держатся адреса в
    туннеле их сетей), а отказ — одной ошибкой в конце."""
    from awgbot.infra import routing
    calls = []

    class _Proc:
        stdout = b""

    def host(args, **kw):
        calls.append(list(args))
        if args[:4] == ["ip", "route", "replace", "default"] and "awglink" in args:
            raise routing.RoutingError("Cannot find device \"awglink\"")
        return _Proc()
    monkeypatch.setattr(routing.base, "_host", host)
    monkeypatch.setattr(routing.base, "_host_ok", lambda args: False)
    monkeypatch.setattr(routing.marking, "_rule_present", lambda: True)
    monkeypatch.setattr(routing.policy, "ensure_mss_clamp", lambda iface="": None)
    with pytest.raises(routing.RoutingError, match="awglink"):
        routing.ensure_policy("awglink", slots=[(1, "awglink"), (2, "awglink2")])
    replaced = [a for a in calls if a[:3] == ["ip", "route", "replace"]]
    assert ["ip", "route", "replace", "default", "dev", "awglink2", "table", str(routing.slot_table(2))] in replaced
    assert any(a[:3] == ["ip", "rule", "add"] and str(routing.slot_table(2)) in a for a in calls), \
        "правило слота 2 не поставлено"
