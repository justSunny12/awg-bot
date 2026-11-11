"""Что перестанет работать в паре серверов после смены выпуска этого сервера
(domain/services/reserve/compat_after.py): чистая функция и слова предупреждения.

Пара после обновления или отката остаётся сопряжённой, а направления считает
матрица (`compat.direction_ready`): выпуск принимающего не младше и линия
совместимости одна. Функция говорит только о том, что изменит само действие:
оба направления (линии разошлись), одно (номер выпуска) или ничего.

Цена ошибки: молчание — администратор обновил один сервер пары через линию
совместимости и узнал, что резерва нет, в день аварии; ложная тревога на
обновлении ВТОРОГО сервера пары (он как раз чинит совместимость) — её
перестают читать; «оба направления» там, где выключится одно, — лишний страх
перед рядовым обновлением.
"""
from __future__ import annotations

import pytest

from awgbot.domain.services.reserve import compat, compat_after

pytestmark = pytest.mark.unit

OLD, NEW = ("4.2.0", "4.0.0"), ("5.0.0", "5.0.0")       # (выпуск, его линия совместимости)


def _peer(pair: tuple, name: str = "Beta") -> dict:
    """Сохранённая сторона второго сервера: выпуск и ЕГО линия (её ставит приём `st`)."""
    return {"version": pair[0], "floor": pair[1], "name": name}


def _after(peer: tuple, here: tuple, target: tuple, name: str = "Beta") -> dict:
    return compat_after.after_action(_peer(peer, name), target[0], target[1],
                                     here_version=here[0], here_floor=here[1])


def _dirs(shift: dict) -> tuple:
    return (bool(shift.get("out")), bool(shift.get("in")), bool(shift.get("line"))) if shift else ()


# ── что именно выключится ───────────────────────────────────────────────────

@pytest.mark.parametrize("why, peer, here, target, want", [
    ("обновление через линию, второй сервер на прежнем выпуске — оба", OLD, OLD, NEW, (True, True, True)),
    ("второй сервер младше и до обновления: «мои → к нему» уже выключено — линия добавит только второе",
     ("4.1.0", "4.0.0"), OLD, NEW, (False, True, True)),
    ("откат через линию, второй сервер остался на новом — оба", NEW, NEW, OLD, (True, True, True)),
    ("обновление в своей линии — только «мои → к нему»", OLD, OLD, ("4.2.1", "4.0.0"), (True, False, False)),
    ("понижение в своей линии — только «его → ко мне»", OLD, OLD, ("4.1.0", "4.0.0"), (False, True, False)),
    ("линия цели неизвестна — судим по номеру: одно направление", OLD, OLD, ("5.0.0", ""), (True, False, False)),
    ("догоняю второй сервер через линию — чиню, а не ломаю", NEW, OLD, NEW, ()),
    ("откат на выпуск второго сервера — чиню", OLD, NEW, OLD, ()),
    ("та же версия", OLD, OLD, OLD, ()),
    ("хотфикс того же выпуска — матрица сравнивает по X.Y.Z", OLD, OLD, ("4.2.0.3", "4.0.0"), ()),
    ("линии разные уже сейчас — действие этого не меняет", OLD, NEW, ("5.0.1", "5.0.0"), ()),
    ("«мои → к нему» выключено уже сейчас — новый выпуск этого не меняет", OLD, ("4.2.1", "4.0.0"),
     ("4.2.2", "4.0.0"), ()),
    ("было выключено «его → ко мне», после обновления — другое направление", ("4.2.1", "4.0.0"), OLD,
     ("4.2.2", "4.0.0"), (True, False, False)),
    ("второй сервер новее номером, но на прежней линии: линию берём у него, а не выводим из номера",
     ("5.1.0", "4.0.0"), OLD, NEW, (True, False, True)),
    ("второй сервер на новой линии выпуском новее цели — обновление сводит линии", ("5.1.0", "5.0.0"), OLD, NEW, ()),
], ids=lambda v: v if isinstance(v, str) and " " in v else None)
def test_only_what_the_action_itself_changes(why, peer, here, target, want):
    assert _dirs(_after(peer, here, target)) == want, why


@pytest.mark.parametrize("peer", [{}, None, {"name": "Beta"}, {"version": "", "name": "Beta"},
                                  {"version": "мусор", "name": "Beta"}],
                         ids=["no-state", "none", "no-version", "empty-version", "garbage"])
def test_without_the_version_of_the_other_server_there_is_nothing_to_say(peer):
    """Второй сервер ещё не назвал выпуск (пара только создана) — предупреждать не о чем."""
    assert compat_after.after_action(peer, "5.0.0", "5.0.0", here_version="4.2.0", here_floor="4.0.0") == {}


def test_a_target_that_is_not_a_version_says_nothing():
    assert compat_after.after_action({"version": "4.2.0"}, "", "5.0.0", here_version="4.2.0", here_floor="4.0.0") == {}


def test_the_line_of_the_other_server_is_the_one_stored_in_its_side():
    """Сторона второго сервера хранит его линию (приём `st`), и предупреждение
    берёт её как есть: тот же выпуск 5.0.0 на своей линии — «догоняю, чиню», на
    прежней — резерва не будет."""
    def side(floor):
        return compat.side(name="Beta", version="5.0.0", caps=[], gen=1, ports=[], ready=True, has_gateway=True,
                           floor=floor)
    assert compat_after.after_action(side("5.0.0"), "5.0.0", "5.0.0", here_version="4.2.0", here_floor="4.0.0") == {}
    shift = compat_after.after_action(side("4.0.0"), "5.0.0", "5.0.0", here_version="4.2.0", here_floor="4.0.0")
    assert (shift["line"], shift["peer_floor"]) == (True, "4.0.0"), shift


def test_a_side_stored_without_the_line_is_read_as_the_matrix_reads_it():
    """Запись без поля (сторона 4.2.0 его не шлёт; запись могла остаться прежнего
    вида) — линия та же, что возьмёт матрица."""
    shift = compat_after.after_action({"version": "4.2.0", "name": "Beta"}, "5.0.0", "5.0.0",
                                      here_version="4.2.0", here_floor="4.0.0")
    assert _dirs(shift) == (True, True, True) and shift["peer_floor"] == compat.LEGACY_FLOOR, shift


# выпуски с их линиями: две линии, по нескольку выпусков на каждой, и выпуск, оставшийся на прежней
# линии с номером новее первого выпуска новой, — догадка «линию видно по номеру» на нём ошибается
_RELEASES = [("4.1.0", "4.0.0"), ("4.2.0", "4.0.0"), ("4.2.1", "4.0.0"), ("4.3.0", "4.0.0"),
             ("5.0.0", "5.0.0"), ("5.0.1", "5.0.0"), ("5.1.0", "5.0.0"), ("5.1.0", "4.0.0")]
_CASES = [(peer, here, target) for peer in _RELEASES for here in _RELEASES for target in _RELEASES]


def _matrix(me: tuple, peer: tuple) -> tuple[bool, bool]:
    """(«мои → к нему» готово, «его → ко мне» готово) — матрицей, при прочих равных готовых."""
    def side(name, pair, port):
        return compat.side(name=name, version=pair[0], caps=list(compat.CAPS), gen=1, ports=[port], ready=True,
                           has_gateway=True, floor=pair[1])
    mine, theirs = {**side("Alpha", me, 51820), "me": True}, side("Beta", peer, 443)
    return compat.direction_ready(mine, theirs)[0], compat.direction_ready(theirs, mine)[0]


@pytest.mark.parametrize("peer, here, target", _CASES,
                         ids=[f"there-{p[0]}/{p[1]}_here-{h[0]}/{h[1]}_to-{t[0]}/{t[1]}" for p, h, t in _CASES])
def test_what_is_named_as_switched_off_is_exactly_what_the_matrix_switches_off(peer, here, target):
    """Перечень выключаемых направлений равен разнице `direction_ready` до и
    после действия: ни молчания о выключенном, ни слова о том, что и так не
    работало или останется."""
    before, after = _matrix(here, peer), _matrix(target, peer)
    lost = (before[0] and not after[0], before[1] and not after[1])
    shift = _after(peer, here, target)
    assert (bool(shift.get("out")), bool(shift.get("in"))) == lost, shift
    assert bool(shift) == any(lost)
    if shift:
        assert shift["line"] == (peer[1] != target[1]), "причина «линии» названа не там"


# ── слова ───────────────────────────────────────────────────────────────────

def test_the_words_for_both_directions_on_an_update():
    assert compat_after.text(_after(OLD, OLD, NEW)) == (
        "Пара с сервером «Beta» останется, но резерв работать не будет: у серверов будут разные линии "
        "совместимости (здесь v5.0.0, там v4.0.0). Заработает, когда «Beta» обновится до v5.0.0")


def test_the_words_for_both_directions_on_a_rollback_are_mirrored():
    assert compat_after.text(_after(NEW, NEW, OLD)) == (
        "Пара с сервером «Beta» останется, но резерв работать не будет: у серверов будут разные линии "
        "совместимости (здесь v4.0.0, там v5.0.0). Заработает, когда этот сервер снова обновится до v5.0.0")


def test_the_words_for_one_direction_name_it_and_the_one_that_stays():
    assert compat_after.text(_after(OLD, OLD, ("4.2.1", "4.0.0"))) == (
        "Пара с сервером «Beta» останется, но переезд пользователей этого сервера на «Beta» работать не будет: "
        "выпуск там (v4.2.0) окажется старше, чем здесь (v4.2.1). Переезд пользователей «Beta» сюда это не "
        "затронет. Заработает, когда «Beta» обновится до v4.2.1")
    assert compat_after.text(_after(OLD, OLD, ("4.1.0", "4.0.0"))) == (
        "Пара с сервером «Beta» останется, но переезд пользователей «Beta» на этот сервер работать не будет: "
        "выпуск здесь (v4.1.0) окажется старше, чем там (v4.2.0). Переезд пользователей этого сервера на «Beta» "
        "это не затронет. Заработает, когда этот сервер снова обновится до v4.2.0")


def test_the_words_end_without_a_period_and_name_a_nameless_server_generally():
    for case in (_after(OLD, OLD, NEW), _after(OLD, OLD, ("4.2.1", "4.0.0")),
                 _after(OLD, OLD, ("4.1.0", "4.0.0"))):
        assert not compat_after.text(case).endswith("."), compat_after.text(case)
    assert "«резерв»" in compat_after.text(_after(OLD, OLD, NEW, name="")), "без имени — общее слово"
