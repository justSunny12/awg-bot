"""Вход ключа: аварийный код, точки кворума, конверт ключа от основы, ключ пакета открытым. Неверный вход — отказ
кодом до любой записи (хранилище, зона, запись DNS не тронуты), «до ключа основы» — `pre_m`."""
from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from awgbot.agent.reserve.model import CODE_WRONG
from awgbot.agent.reserve.take.model import CodeSecret, SharesSecret
from awgbot.agent.reserve.take.proc.model import K_WAIT_S, OpenData

from ._make import (BOX, CODE, GEN, OID, POINT, QBOX, QPOINTS, SEALED, TARGET, button_data, code_data, given_data,
                    make, shares_data, step_of)

TOUCHING = ("store_mount", "take", "webhook_cert", "guest_put")


def _untouched(rig) -> None:
    assert not any(op in TOUCHING for op in rig.host_ops()), f"служба хоста тронута до ключа: {rig.host_ops()}"
    assert rig.dns.calls_of("put") == [], "запись DNS тронута до ключа"
    assert rig.opener.calls_of("build") == [], "база гостя собиралась до ключа"


def test_the_right_code_takes_the_key_from_m(tmp_path: Path) -> None:
    """Цена ошибки: агент не узнаёт, чем снят ключ пакета, — по коду не ставится отметка «ключ основы мне известен»
    (`exposed`), и основа после возврата не меняет `M`, хотя код его раскрыл."""
    rig = make(tmp_path)
    assert rig.run(code_data()) == 0, f"открытие по верному коду не прошло: {rig.kinds()}"
    assert step_of(rig, "key").by == "m", f"шаг ключа не говорит «снят из M»: {step_of(rig, 'key')!r}"
    assert rig.boxes.calls_of("by_code") == [{"code": CODE, "point": bytes.fromhex(POINT), "box": bytes.fromhex(BOX)}]


def test_a_wrong_code_is_a_code_failure_before_m_and_touches_nothing(tmp_path: Path) -> None:
    """Цена ошибки: неверный код поднимает зону или трогает запись — пользователи основы уходят на резерв без ключа;
    без `pre_m` агент ставит отметку «ключ основы известен» по коду, которого никто не знал; код не из `CODE_WRONG` —
    попытка не идёт в счёт, и код подбирают без предела."""
    rig = make(tmp_path)
    data = code_data(code=CodeSecret(code="DUMMY-CODE-WRNG-WRNG-WRNG-WRNG", point=POINT, box=BOX))
    assert rig.run(data) == 1, "неверный код не дал кода выхода 1"
    fail = rig.fail()
    assert fail.fail in CODE_WRONG, f"неверный код — не «код не подошёл»: {fail.fail!r}"
    assert fail.pre_m is True, "отказ до ключа основы без pre_m"
    assert fail.record_changed is False
    _untouched(rig)


def test_a_code_box_of_another_m_is_a_code_failure_too(tmp_path: Path) -> None:
    """Цена ошибки: ящик кода прежнего поколения ключей «открывает» что-то и процесс идёт дальше с чужим `M` — либо
    отказ не считается «код не подошёл», и счёт попыток не растёт."""
    rig = make(tmp_path)
    data = code_data(code=CodeSecret(code=CODE, point=POINT, box=(b"\x01" * 48).hex()))
    assert rig.run(data) == 1
    fail = rig.fail()
    assert fail.fail in CODE_WRONG and fail.pre_m is True, f"ящик чужого M: {fail!r}"
    _untouched(rig)


def test_points_of_the_quorum_take_the_key_from_m(tmp_path: Path) -> None:
    """Цена ошибки: при «забираю» по кворуму точки шлюзов не собирают `M` — автоматический переезд при мёртвой основе
    не происходит."""
    rig = make(tmp_path)
    assert rig.run(shares_data()) == 0, f"открытие по точкам не прошло: {rig.kinds()}"
    assert step_of(rig, "key").by == "m"
    call = rig.boxes.calls_of("by_shares")[0]
    assert dict(call["points"]) == {x: bytes.fromhex(y) for x, y in QPOINTS}, "точки дошли до ящика не те"
    assert call["box"] == bytes.fromhex(QBOX)


def test_fewer_points_than_the_threshold_fail_as_too_few_before_m(tmp_path: Path) -> None:
    """Цена ошибки: точек меньше порога — процесс пробует собрать `M` и выдаёт «ключ не собрался» или трассу —
    администратор ищет порчу ящика, когда шлюзов просто мало."""
    rig = make(tmp_path)
    data = shares_data(points=QPOINTS[:2], t=3)
    assert rig.run(data) == 1
    fail = rig.fail()
    assert fail.fail == "shares_few" and fail.pre_m is True, f"мало точек: {fail!r}"
    _untouched(rig)


def test_points_of_another_box_fail_as_not_assembled(tmp_path: Path) -> None:
    """Цена ошибки: ящик кворума не открылся — отказ выдаётся за «мало точек» или идёт дальше; агент не различает
    «шлюзов мало» и «состав сменился» (ящик другого поколения)."""
    rig = make(tmp_path)
    data = dataclasses.replace(shares_data(), shares=SharesSecret(points=QPOINTS, box=(b"\x02" * 48).hex(), t=2))
    assert rig.run(data) == 1
    fail = rig.fail()
    assert fail.fail == "shares_mismatch" and fail.pre_m is True, f"ящик кворума не открылся: {fail!r}"
    _untouched(rig)


def test_a_garbled_point_fails_as_share_form(tmp_path: Path) -> None:
    """Цена ошибки: точка не в hex роняет процесс трассой или проходит дальше — в stderr юнита попадает разбор
    точки, а агент не получает кода срыва."""
    rig = make(tmp_path)
    bad = ((1, "zz-not-hex"), (3, QPOINTS[1][1]))
    data = dataclasses.replace(shares_data(), shares=SharesSecret(points=bad, box=QBOX, t=2))
    assert rig.run(data) == 1
    fail = rig.fail()
    assert fail.fail == "share_form" and fail.pre_m is True, f"точка не по форме: {fail!r}"
    _untouched(rig)


def test_no_secret_at_all_is_no_secret(tmp_path: Path) -> None:
    """Цена ошибки: вход без ключа (ни точек, ни кода, ни конверта, ни ключа) доходит до пакета — отказ получает
    чужой код, и администратор ищет беду в пакете."""
    rig = make(tmp_path)
    data = OpenData(oid=OID, kind="dead", pkg_gen=GEN, target=TARGET)
    assert rig.run(data) == 1
    fail = rig.fail()
    assert fail.fail == "no_secret" and fail.pre_m is True, f"вход без ключа: {fail!r}"
    _untouched(rig)


def test_two_secrets_at_once_are_an_input_failure(tmp_path: Path) -> None:
    """Цена ошибки: вход с кодом и точками одновременно («ровно одно из») открывается одним из них наугад — граница
    `cut` ставится или не ставится в зависимости от того, что выбрал процесс."""
    rig = make(tmp_path)
    data = code_data(shares=SharesSecret(points=QPOINTS, box=QBOX, t=2))
    assert rig.run(data) == 1
    fail = rig.fail()
    assert fail.fail == "input", f"два ключа во входе: {fail!r}"
    _untouched(rig)


def test_a_given_k_opens_without_m(tmp_path: Path) -> None:
    """Цена ошибки: ключ пакета, данный в терминале, проходит через ящики (нужен `M`, которого нет) — ручное открытие
    по ключу невозможно."""
    rig = make(tmp_path)
    assert rig.run(given_data()) == 0, f"открытие по данному ключу не прошло: {rig.kinds()}"
    assert step_of(rig, "key").by == "k_given"
    assert rig.boxes.calls_of("by_code") == [] and rig.boxes.calls_of("by_shares") == []


@pytest.mark.parametrize("k", ["zz" * 32, "ab" * 10, "DUMMY"])
def test_a_given_k_not_of_the_form_is_key_form(tmp_path: Path, k: str) -> None:
    """Цена ошибки: ключ не того вида (не hex, не той длины) пробует открыть пакет и даёт «пакет испорчен» — человек
    ищет беду в пакете, а не в набранном ключе."""
    rig = make(tmp_path)
    assert rig.run(given_data(k=k)) == 1
    fail = rig.fail()
    assert fail.fail == "key_form", f"ключ не по форме: {fail!r}"
    _untouched(rig)


def test_a_given_k_that_is_not_the_key_of_the_package_is_wrong_key(tmp_path: Path) -> None:
    """Цена ошибки: чужой ключ пакета выдаётся за порчу пакета — попытка не в счёт «код не подошёл»."""
    rig = make(tmp_path)
    assert rig.run(given_data(k=(b"\x01" * 32).hex())) == 1
    fail = rig.fail()
    assert fail.fail == "wrong_key", f"чужой ключ пакета: {fail!r}"
    _untouched(rig)


def test_a_button_move_publishes_a_one_time_key_first_and_takes_k_from_the_envelope(tmp_path: Path) -> None:
    """Цена ошибки: разовый ключ процесса не сказан агенту первым шагом — основа не может запечатать ему `K`, переезд
    кнопкой стоит до срока; ключ снят не из конверта — `go` основы не используется."""
    rig = make(tmp_path)
    assert rig.run(button_data(), line=SEALED) == 0, f"переезд кнопкой не прошёл: {rig.kinds()}"
    assert rig.kinds()[0] == "eph", f"первым шагом сказан не разовый ключ: {rig.kinds()}"
    eph = step_of(rig, "eph")
    assert eph.pkg_gen == GEN, "в шаге разового ключа не то поколение пакета"
    assert len(eph.eph) == 64 and bytes.fromhex(eph.eph), f"открытая часть разового ключа не 32 байта hex: {eph.eph!r}"
    assert step_of(rig, "key").by == "k_sealed"
    call = rig.seal.calls_of("open_sealed_k")[0]
    assert (call["gen"], call["oid"]) == (GEN, OID), "конверт открыт не под это поколение и не этот номер открытия"
    assert call["eph_priv"].hex() != eph.eph, "конверт открыт открытой частью разового ключа, а не закрытой"


def test_a_button_move_without_the_envelope_in_time_is_key_timeout(tmp_path: Path) -> None:
    """Цена ошибки: процесс ждёт конверт ключа дольше `K_WAIT_S` или поднимает зону без ключа — переезд кнопкой
    висит, пока основа сама не сорвёт его, а агент не получает кода «ключ не пришёл»."""
    rig = make(tmp_path)
    assert rig.run(button_data(), line=None) == 1
    fail = rig.fail()
    assert fail.fail == "key_timeout" and fail.pre_m is True, f"конверт не пришёл: {fail!r}"
    budgets = [c["budget_s"] for c in rig.intake.calls_of("line")]
    assert budgets and all(0 < b <= K_WAIT_S for b in budgets), f"срок ожидания конверта не в пределах: {budgets}"
    _untouched(rig)


@pytest.mark.parametrize(("line", "code"), [("not-hex-at-all", "key_form"), ((b"\x03" * 72).hex(), "wrong_key")])
def test_a_bad_envelope_is_a_code_failure(tmp_path: Path, line: str, code: str) -> None:
    """Цена ошибки: конверт не по форме или чужой поднимает трассу либо зону — основа не узнаёт, что `go` не подошёл,
    и попытка не в счёт."""
    rig = make(tmp_path)
    assert rig.run(button_data(), line=line) == 1
    fail = rig.fail()
    assert fail.fail == code and fail.fail in CODE_WRONG, f"плохой конверт: {fail!r}"
    _untouched(rig)
