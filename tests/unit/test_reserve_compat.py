"""Матрица готовности направлений пары (domain/services/reserve/compat.py):
`direction_ready(src, dst)` — «пользователи src → на dst» — и старший общий
формат пакета.

Правило вычисляется, списка совместимых версий нет: готовы обе стороны,
резерв читает формат пакета и умеет зону, гостевой канал и голосование,
у отдающего есть шлюз с `rsv1`, выпуск принимающего не младше (по X.Y.Z),
линия совместимости одна, поколение AWG одно, порты пользователей не
пересекаются, пакет у резерва свежий.

Цена ошибки: направление «готово», а резерв не прочитает пакет или поднимет
пользователей на другом поколении AWG, — в аварии пользователи переедут в никуда;
направление «не готово» без причины — админ не знает, что чинить, и резерва
у него на деле нет.
"""
from __future__ import annotations

import pytest

from awgbot.common import pairid1
from awgbot.domain.services.reserve import compat

pytestmark = pytest.mark.unit


def _side(**over) -> dict:
    kw = dict(name="Alpha", version="4.0.0", caps=list(compat.CAPS), gen=1, ports=[51820], ready=True,
              has_gateway=True, floor="4.0.0")
    kw.update(over)
    return compat.side(**kw)


# ── таблица истинности: норма и по одному сломанному условию ────────────────

def test_two_equal_sides_are_ready_both_ways():
    a, b = _side(), _side(name="Beta", ports=[443])
    assert compat.direction_ready(a, b) == (True, ""), "одинаковые стороны — оба направления"
    assert compat.direction_ready(b, a) == (True, "")


# (что ломаем у src, у dst, кусок причины)
_BROKEN = [
    ("версия src не читается", dict(version="мусор"), {}, "версия"),
    ("версия dst не читается", {}, dict(version=""), "версия"),
    ("src не готов", dict(ready=False), {}, "выключено «Готов быть резервом»"),
    ("dst не готов", {}, dict(ready=False), "у «Beta» выключено «Готов быть резервом»"),
    ("нет общего формата пакета", {}, dict(caps=["pair1", "zone1", "guest1", "vote1", "id1"]), "формат"),
    ("dst не умеет зону", {}, dict(caps=[pairid1.PKG, "guest1", "vote1", "id1"]), "принимать пользователей"),
    ("dst не умеет гостевой канал", {}, dict(caps=[pairid1.PKG, "zone1", "vote1", "id1"]), "принимать пользователей"),
    ("dst не умеет голосование", {}, dict(caps=[pairid1.PKG, "zone1", "guest1", "id1"]), "не поддерживает кворум"),
    ("у src нет шлюза rsv1", dict(has_gateway=False), {}, "шлюз"),
    ("dst младше src", dict(version="4.1.0"), dict(version="4.0.0"), "не младше"),
    ("разные линии совместимости", {}, dict(floor="5.0.0"), "линии"),
    ("разные поколения AWG", dict(gen=1), dict(gen=2), "поколения"),
    ("входящий порт AWG у обоих", dict(ports=[51820, 443]), dict(ports=[443]), "443"),
]


@pytest.mark.parametrize("why,src_over,dst_over,frag", _BROKEN, ids=[b[0] for b in _BROKEN])
def test_each_broken_condition_alone_closes_the_direction_and_names_why(why, src_over, dst_over, frag):
    src, dst = _side(**src_over), _side(**{"name": "Beta", "ports": [8443], **dst_over})
    ok, reason = compat.direction_ready(src, dst)
    assert ok is False, f"{why}: направление осталось готовым"
    assert frag in reason, f"{why}: причина «{reason}» не называет, что чинить"


def test_a_stale_package_closes_the_direction_last():
    """Свежесть пакета — последнее условие: при прочих готовых строка карточки
    говорит именно про устаревшие данные."""
    ok, reason = compat.direction_ready(_side(), _side(name="Beta", ports=[443]), pkg_fresh=False)
    assert (ok, "устарели" in reason) == (False, True), reason


def _me(**over) -> dict:
    """Своя сторона — как её собирает my_side(): с признаком `me`."""
    return {**_side(**over), "me": True}


def test_readiness_off_names_the_side_it_is_off_on():
    """Выключенная готовность — с какой стороны: своя — «здесь выключено»,
    чужая — по имени, в обоих направлениях. Безымянное «сторона не готова»
    отправляло админа искать переключатель не на том сервере."""
    beta = _side(name="Beta", ports=[443])
    off = "выключено «Готов быть резервом»"
    assert compat.direction_ready(_me(ready=False), beta) == (False, f"здесь {off}"), "своя отдающая — не «здесь»"
    assert compat.direction_ready(beta, _me(ready=False)) == (False, f"здесь {off}"), "своя принимающая — не «здесь»"
    assert compat.direction_ready(_side(name="Beta", ready=False, ports=[443]), _me()) == (False, f"у «Beta» {off}")
    assert compat.direction_ready(_me(), _side(name="Beta", ready=False, ports=[443])) == (False, f"у «Beta» {off}")


def test_the_own_side_is_recognised_by_the_flag_not_by_the_name(monkeypatch):
    """Два сервера с одинаковым именем (оба «Сервер 1» по умолчанию): своя
    сторона — по признаку, а не по совпадению имени; иначе выключенная
    готовность второго сервера читалась бы как «здесь выключено», и админ
    включал бы уже включённое у себя."""
    from awgbot.common import config
    monkeypatch.setattr(config, "SERVER_NAME", "Alpha")
    twin = _side(name="Alpha", ready=False, ports=[443])
    assert compat.direction_ready(_me(), twin) == (False, "у «Alpha» выключено «Готов быть резервом»")
    assert compat.direction_ready(_me(ready=False), _side(name="Alpha", ports=[443])) == \
        (False, "здесь выключено «Готов быть резервом»")
    zone = "на сервере нет dnsmasq — резолвер зоны не поднимется"
    ok, why = compat.direction_ready(_me(), _side(name="Alpha", ports=[443], zone=zone))
    assert (ok, why) == (False, f"у «Alpha»: {zone}"), "зона второго сервера-тёзки названа «здесь»"
    ok, why = compat.direction_ready(_side(name="Alpha", ports=[443]), {**_me(), "zone": zone})
    assert (ok, why) == (False, f"здесь: {zone}"), why


def test_my_side_carries_the_own_flag(monkeypatch):
    """Признак своей стороны ставит только my_side(): без него вся разметка
    «здесь / у «Beta»» в карточке и на главной перепутана."""
    monkeypatch.setattr(compat, "zone_why", lambda: "")
    me = compat.my_side(ready=True, has_gateway=True, ports=[51820])
    assert me.get("me") is True
    assert not compat.side(name="Beta", version="4.0.0", caps=[], gen=0, ports=[], ready=True,
                           has_gateway=False, floor="4.0.0").get("me"), "чужая сторона помечена своей"


# ── «новый принимает старого» и мелочи версий ───────────────────────────────

def test_the_sealed_key_capability_is_declared_and_does_not_decide_the_direction():
    """`seal1` — в CAPS (резерв говорит основе, что примет ключ пакета только
    конвертом); направление по-прежнему решают версия и прежние возможности:
    без `seal1` у резерва кнопку переезда убирает `reserve_move_check`, а не
    матрица — иначе аварийный путь по долям, которому конверт не нужен,
    закрылся бы тоже."""
    assert "seal1" in compat.CAPS
    old = _side(name="Beta", ports=[443], caps=[c for c in compat.CAPS if c != "seal1"])
    assert compat.direction_ready(_side(), old) == (True, ""), "без seal1 закрылось направление по долям"
    assert compat.direction_ready(old, _side())[0] is True


def test_different_versions_make_only_the_newer_one_a_reserve():
    """Разные выпуски: пользователи старого — к новому можно, обратно — нет."""
    old, new = _side(version="4.0.0"), _side(name="Beta", version="4.1.0", ports=[443])
    assert compat.direction_ready(old, new)[0] is True, "новый не принял пользователей старого"
    ok, reason = compat.direction_ready(new, old)
    assert ok is False and "не младше" in reason, reason


def test_the_hotfix_digit_does_not_split_the_pair():
    """Хотфикс (четвёртая цифра) — одна и та же линия: X.Y.Z равны — оба направления."""
    a, b = _side(version="4.0.0"), _side(name="Beta", version="4.0.0.3", ports=[443])
    assert compat.direction_ready(a, b)[0] and compat.direction_ready(b, a)[0]


def test_an_unknown_generation_does_not_block():
    """Поколение 0 — сторона его не прочитала (стенд без манифеста): не повод
    закрывать направление, проверка — только когда известны оба."""
    assert compat.direction_ready(_side(gen=0), _side(name="Beta", gen=2, ports=[443]))[0] is True


def test_a_gateway_on_one_side_opens_only_its_own_direction():
    """Шлюз с `rsv1` только у Alpha: её пользователи к Beta переехать могут
    (падение подтвердит её шлюз), пользователи Beta к Alpha — нет."""
    alpha, beta = _side(has_gateway=True), _side(name="Beta", has_gateway=False, ports=[443])
    assert compat.direction_ready(alpha, beta) == (True, "")
    ok, reason = compat.direction_ready(beta, alpha)
    assert ok is False and "шлюз" in reason, reason


# ── формат пакета ────────────────────────────────────────────────────────────

def test_the_package_format_is_the_newest_common_one_or_empty():
    assert compat.pkg_format([pairid1.PKG, "zone1"], [pairid1.PKG]) == pairid1.PKG
    assert compat.pkg_format([pairid1.PKG], list(pairid1.PKG_FORMATS_PRIOR)) == "", \
        "общего формата нет — пусто, а не первый попавшийся"
    assert compat.pkg_format([], []) == ""


def test_side_normalises_what_came_over_the_channel():
    """`side` из полей `hello`/`st`: None и строки не роняют матрицу."""
    s = compat.side(name="Beta", version=None, caps=None, gen=None, ports=None, ready=1, has_gateway=0,
                    floor="5.0.0")
    assert s == {"name": "Beta", "version": "", "caps": [], "gen": 0, "ports": [], "ready": True, "gw": False,
                 "floor": "5.0.0", "zone": ""}
    assert compat.direction_ready(s, _side())[0] is False, "сторона без версии оказалась готовой"


# ── линия совместимости стороны ─────────────────────────────────────────────

def test_a_side_is_not_built_without_its_line():
    """Умолчания нет: подставленная в чужую сторону своя линия делала проверку
    линии всегда «равны»."""
    with pytest.raises(TypeError):
        compat.side(name="Beta", version="4.2.0", caps=[], gen=0, ports=[], ready=True, has_gateway=True)


def test_the_line_of_a_side_that_did_not_name_it_is_the_line_of_the_pair_minimum():
    """Поле не шлют только выпуски до его появления — от минимума пары до
    последнего без поля, и все они на одной линии. Своя линия сюда не годится:
    она сдвинется, а молчащая сторона останется на прежней."""
    assert compat.LEGACY_FLOOR == "4.0.0"
    assert compat.side_line({"floor": compat.LEGACY_FLOOR}) <= compat.side_line({"floor": compat.PAIR_FLOOR}), \
        "линия молчащей стороны старше минимума пары — такого выпуска в паре быть не может"
    for absent in (None, ""):
        assert compat.peer_floor(absent) == "4.0.0"


@pytest.mark.parametrize("raw, want", [("5.0.0", "5.0.0"), ("v5.0.0", "5.0.0"), (" 5.1.0 ", "5.1.0"),
                                       ("5.0.0.2", "5.0.0")])
def test_a_named_line_is_kept_as_x_y_z(raw, want, caplog):
    with caplog.at_level("WARNING"):
        assert compat.peer_floor(raw) == want
    assert not caplog.records, "верное значение — без строки в журнале"


@pytest.mark.parametrize("raw", ["мусор", "5.x.0", 5, 5.5, ["5.0.0"], {"v": 1}, True],
                         ids=["word", "letter", "int", "float", "list", "dict", "bool"])
def test_a_line_that_is_not_a_version_counts_as_absent_and_is_logged_once(raw, caplog, monkeypatch):
    monkeypatch.setattr(compat, "_BAD_FLOOR", {})
    with caplog.at_level("WARNING"):
        assert compat.peer_floor(raw) == compat.LEGACY_FLOOR
        assert compat.peer_floor(raw) == compat.LEGACY_FLOOR
    said = [r for r in caplog.records if "линия совместимости" in r.getMessage()]
    assert len(said) == 1, "то же значение приходит с каждым st — строка одна"


def test_a_stored_side_without_a_line_is_on_the_legacy_line():
    """Запись прежнего вида (или обрезанная) — как сторона, не приславшая поле."""
    bare = {k: v for k, v in _side(name="Beta", ports=[443]).items() if k != "floor"}
    assert compat.direction_ready(_side(floor=compat.LEGACY_FLOOR), bare) == (True, "")
    assert compat.direction_ready(bare, _side(floor="5.0.0"))[1] == "у серверов разные линии совместимости"


def test_lines_are_compared_as_versions_not_as_strings():
    a, b = _side(floor="4.0.0"), _side(name="Beta", ports=[443], floor="v4.0.0.1")
    assert compat.direction_ready(a, b) == (True, ""), "та же линия, записанная иначе, разошлась"


@pytest.mark.parametrize("new_is_me", [True, False], ids=["the-new-server-counts", "the-old-server-counts"])
def test_one_server_on_a_new_line_closes_both_directions_from_either_point_of_view(new_is_me):
    """Один сервер перешёл на новую линию, второй остался: резерва нет в обе
    стороны, кто бы ни считал. Версии равны, чтобы причину назвала именно линия
    (правило «не младше» стоит раньше)."""
    new = _side(name="Alpha", version="5.0.0", floor="5.0.0")
    old = _side(name="Beta", version="5.0.0", ports=[443], floor="4.0.0")
    if new_is_me:
        new = {**new, "me": True}
    else:
        old = {**old, "me": True}
    assert compat.direction_ready(new, old) == (False, "у серверов разные линии совместимости")
    assert compat.direction_ready(old, new) == (False, "у серверов разные линии совместимости")


def test_a_new_line_next_to_4_2_0_leaves_no_direction_whatever_the_first_reason():
    """Живой случай: выпуск новой линии и 4.2.0. Одно направление закрывает
    «не младше», второе — только линия: без неё пользователи 4.2.0 «переезжали»
    бы на сервер, чьи данные их серверу не вернуть."""
    new = {**_side(name="Alpha", version="5.0.0", floor="5.0.0"), "me": True}
    old = _side(name="Beta", version="4.2.0", ports=[443], floor=compat.peer_floor(None))
    out, inn = compat.direction_ready(new, old), compat.direction_ready(old, new)
    assert out[0] is False and "не младше" in out[1], out
    assert inn == (False, "у серверов разные линии совместимости")
