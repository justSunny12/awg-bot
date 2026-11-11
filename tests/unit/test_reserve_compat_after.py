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


def _after(peer_version: str, here: tuple, target: tuple, name: str = "Beta") -> dict:
    return compat_after.after_action({"version": peer_version, "name": name}, target[0], target[1],
                                     here_version=here[0], here_floor=here[1])


def _dirs(shift: dict) -> tuple:
    return (bool(shift.get("out")), bool(shift.get("in")), bool(shift.get("line"))) if shift else ()


# ── что именно выключится ───────────────────────────────────────────────────

@pytest.mark.parametrize("why, peer, here, target, want", [
    ("обновление через линию, второй сервер на прежнем выпуске — оба", "4.2.0", OLD, NEW, (True, True, True)),
    ("второй сервер ниже новой линии, выпуск другой — тоже оба", "4.1.0", OLD, NEW, (True, True, True)),
    ("откат через линию, второй сервер остался на новом — оба", "5.0.0", NEW, OLD, (True, True, True)),
    ("обновление в своей линии — только «мои → к нему»", "4.2.0", OLD, ("4.2.1", "4.0.0"), (True, False, False)),
    ("понижение в своей линии — только «его → ко мне»", "4.2.0", OLD, ("4.1.0", "4.0.0"), (False, True, False)),
    ("линия цели неизвестна — судим по номеру: одно направление", "4.2.0", OLD, ("5.0.0", ""), (True, False, False)),
    ("догоняю второй сервер через линию — чиню, а не ломаю", "5.0.0", OLD, NEW, ()),
    ("откат на выпуск второго сервера — чиню", "4.2.0", NEW, OLD, ()),
    ("та же версия", "4.2.0", OLD, OLD, ()),
    ("хотфикс того же выпуска — матрица сравнивает по X.Y.Z", "4.2.0", OLD, ("4.2.0.3", "4.0.0"), ()),
    ("линии разные уже сейчас — действие этого не меняет", "4.2.0", NEW, ("5.0.1", "5.0.0"), ()),
    ("«мои → к нему» выключено уже сейчас — новый выпуск этого не меняет", "4.2.0", ("4.2.1", "4.0.0"),
     ("4.2.2", "4.0.0"), ()),
    ("было выключено «его → ко мне», после обновления — другое направление", "4.2.1", OLD, ("4.2.2", "4.0.0"),
     (True, False, False)),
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


def test_the_line_stored_in_the_side_of_the_other_server_is_not_taken_for_its_own():
    """В сохранённой стороне второго сервера `floor` — наша же линия (умолчание
    `compat.side`: в `st` он её не называет). Догоняя второй сервер через линию,
    по этому полю вышло бы «линии разойдутся» — на обновлении, которое их сводит."""
    peer = compat.side(name="Beta", version="5.0.0", caps=[], gen=1, ports=[], ready=True, has_gateway=True,
                       floor="4.0.0")
    assert compat_after.after_action(peer, "5.0.0", "5.0.0", here_version="4.2.0", here_floor="4.0.0") == {}


def test_the_prediction_agrees_with_the_matrix_on_true_lines():
    """То, что названо выключенным, матрица после действия и вправду выключает —
    при сторонах с их настоящими линиями; что не названо — остаётся как было."""
    def side(name, pair):
        return compat.side(name=name, version=pair[0], caps=list(compat.CAPS), gen=1,
                           ports=[51820 if name == "Alpha" else 443], ready=True, has_gateway=True, floor=pair[1])
    lines = {"4.1.0": "4.0.0", "4.2.0": "4.0.0", "4.2.1": "4.0.0", "5.0.0": "5.0.0", "5.0.1": "5.0.0"}
    for peer_v in lines:
        for here_v in lines:
            for target_v in lines:
                peer, here, target = (peer_v, lines[peer_v]), (here_v, lines[here_v]), (target_v, lines[target_v])
                shift = _after(peer_v, here, target)
                before = (compat.direction_ready(side("Alpha", here), side("Beta", peer))[0],
                          compat.direction_ready(side("Beta", peer), side("Alpha", here))[0])
                after = (compat.direction_ready(side("Alpha", target), side("Beta", peer))[0],
                         compat.direction_ready(side("Beta", peer), side("Alpha", target))[0])
                case = f"второй {peer_v}, здесь {here_v} → {target_v}: {shift}"
                if shift.get("out"):
                    assert not after[0], f"названо выключенным, а матрица пускает: {case}"
                if shift.get("in"):
                    assert not after[1], f"названо выключенным, а матрица пускает: {case}"
                # линию выпуска, которого нет ни здесь, ни в цели, функция не знает — полнота только там, где знает
                if not shift and peer_v in (here_v, target_v):
                    assert not ((before[0] and not after[0]) or (before[1] and not after[1])), \
                        f"направление выключится, а предупреждения нет: {case}"


# ── слова ───────────────────────────────────────────────────────────────────

def test_the_words_for_both_directions_on_an_update():
    assert compat_after.text(_after("4.2.0", OLD, NEW)) == (
        "Пара с сервером «Beta» останется, но резерв работать не будет: у серверов будут разные линии "
        "совместимости (здесь v5.0.0, там v4.0.0). Заработает, когда «Beta» обновится до v5.0.0")


def test_the_words_for_both_directions_on_a_rollback_are_mirrored():
    assert compat_after.text(_after("5.0.0", NEW, OLD)) == (
        "Пара с сервером «Beta» останется, но резерв работать не будет: у серверов будут разные линии "
        "совместимости (здесь v4.0.0, там v5.0.0). Заработает, когда этот сервер снова обновится до v5.0.0")


def test_the_words_when_the_line_of_the_other_server_is_only_known_to_be_lower():
    assert compat_after.text(_after("4.1.0", OLD, NEW)) == (
        "Пара с сервером «Beta» останется, но резерв работать не будет: у серверов будут разные линии "
        "совместимости (здесь v5.0.0, выпуск «Beta» — v4.1.0). Заработает, когда «Beta» обновится до v5.0.0")


def test_the_words_for_one_direction_name_it_and_the_one_that_stays():
    assert compat_after.text(_after("4.2.0", OLD, ("4.2.1", "4.0.0"))) == (
        "Пара с сервером «Beta» останется, но переезд пользователей этого сервера на «Beta» работать не будет: "
        "выпуск там (v4.2.0) окажется старше, чем здесь (v4.2.1). Переезд пользователей «Beta» сюда это не "
        "затронет. Заработает, когда «Beta» обновится до v4.2.1")
    assert compat_after.text(_after("4.2.0", OLD, ("4.1.0", "4.0.0"))) == (
        "Пара с сервером «Beta» останется, но переезд пользователей «Beta» на этот сервер работать не будет: "
        "выпуск здесь (v4.1.0) окажется старше, чем там (v4.2.0). Переезд пользователей этого сервера на «Beta» "
        "это не затронет. Заработает, когда этот сервер снова обновится до v4.2.0")


def test_the_words_end_without_a_period_and_name_a_nameless_server_generally():
    for case in (_after("4.2.0", OLD, NEW), _after("4.2.0", OLD, ("4.2.1", "4.0.0")),
                 _after("4.2.0", OLD, ("4.1.0", "4.0.0"))):
        assert not compat_after.text(case).endswith("."), compat_after.text(case)
    assert "«резерв»" in compat_after.text(_after("4.2.0", OLD, NEW, name="")), "без имени — общее слово"
