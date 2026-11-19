"""Открытие целиком каждым входом: шаги агенту по порядку, вызовы службы хоста по порядку, граница `cut` и держатель
в сборке базы гостя, итог процесса."""
from __future__ import annotations

from pathlib import Path

from ._make import (K, MARKS, SEALED, TARGET, VPN, before, button_data, code_data, given_data, make, parts,
                    shares_data, step_of)

ORDER_FULL = ["key", "parts", "journal", "store", "clone_up", "record_try", "record_set", "record_fact", "done"]


def _subsequence(seq: list[str], want: list[str]) -> bool:
    it = iter(seq)
    return all(x in it for x in want)


def test_an_opening_by_code_says_every_step_in_order_and_ends_done(tmp_path: Path) -> None:
    """Цена ошибки: шаги приходят агенту не по порядку или пропущены — автомат `in` не узнаёт, что клоны подняты
    (`up` основе не идёт) или что запись сменена (зона снимается при срыве после смены записи, пользователи теряют
    VPN)."""
    rig = make(tmp_path)
    assert rig.run(code_data()) == 0, f"открытие по коду не дошло до done: {rig.kinds()}"
    assert _subsequence(rig.kinds(), ORDER_FULL), f"шаги не по порядку: {rig.kinds()}"
    assert rig.kinds()[-1] == "done", "последним сказан не done"
    assert "fail" not in rig.kinds() and "eph" not in rig.kinds()
    assert step_of(rig, "done").record_skipped is False


def test_an_opening_by_code_puts_the_cut_of_its_start_into_the_epoch_row(tmp_path: Path) -> None:
    """Цена ошибки: граница `cut` не ложится в строку эпохи гостя — бывшая основа после возврата связи переносит свои
    решения, сделанные уже после «перехода на ручнике», поверх данных резерва."""
    rig = make(tmp_path)
    start = rig.clock.moment()
    assert rig.run(code_data()) == 0
    call = rig.opener.calls_of("build")[0]
    assert call["cut"] == start, f"граница cut не момент старта процесса: {call['cut']!r} вместо {start!r}"
    assert call["button"] is False, "открытие по коду собрано как следование за основой"
    assert call["k"] == K, "база гостя собрана не ключом пакета"
    assert call["marks"] == MARKS, "отметки снимка дошли до сборщика не те"


def test_the_cut_is_the_start_moment_even_when_the_journal_step_runs_later(tmp_path: Path) -> None:
    """Цена ошибки: граница берётся в момент шага журнала, а не старта — решения основы, сделанные между вводом кода и
    сборкой базы (минуты на большом пакете), считаются решениями «ещё основы» и переносятся."""
    rig = make(tmp_path)
    start = rig.clock.moment()
    rig.seal.reset("open_k").answer_with("open_k", lambda blob, m: (rig.clock.shift(minutes=3), K)[1])
    rig.seal.reset("open_parts").answer_with("open_parts", lambda blob, k: (rig.clock.shift(minutes=4), parts())[1])
    assert rig.run(code_data()) == 0, f"{rig.kinds()}"
    assert rig.opener.calls_of("build")[0]["cut"] == start, "граница cut сдвинулась вслед за часами"


def test_the_direct_form_from_the_terminal_puts_the_cut_too(tmp_path: Path) -> None:
    """Цена ошибки: прямое открытие из терминала (агента нет, шаги не доходят) теряет границу — поднявшийся агент
    принимает эпизод без правила `cut`."""
    rig = make(tmp_path)
    # агент молчит: исполнение `Steps` повторяет и идёт дальше без него, процессу ничего не бросает (шапка `api.py`);
    # момента старта у агента процесс не спрашивает
    rig.steps.reset("step").answer("step", None)
    start = rig.clock.moment()
    code = rig.run(code_data(), started=False)
    assert rig.opener.calls_of("build"), "без агента база гостя не собиралась"
    assert rig.opener.calls_of("build")[0]["cut"] == start, "без агента граница cut не легла"
    assert code == 0, "без агента процесс не дошёл до конца (итог агент узнаёт по коду юнита)"


def test_an_opening_by_quorum_points_has_no_cut_and_holds_the_epoch(tmp_path: Path) -> None:
    """Цена ошибки: при открытии по голосам ставится граница — бывшая основа отбрасывает решения, которые были
    решениями ещё основы до её ограждения."""
    rig = make(tmp_path)
    assert rig.run(shares_data()) == 0, f"открытие по точкам не дошло до done: {rig.kinds()}"
    call = rig.opener.calls_of("build")[0]
    assert call["cut"] is None, f"у открытия по голосам граница cut: {call['cut']!r}"
    assert call["button"] is False, "открытие по голосам собрано как следование за основой"
    assert _subsequence(rig.kinds(), ORDER_FULL), f"шаги не по порядку: {rig.kinds()}"


def test_a_button_move_follows_the_primary_without_cut_and_without_touching_the_record(tmp_path: Path) -> None:
    """Цена ошибки: переезд кнопкой берёт эпоху сам (два держателя до передачи бота) или меняет запись, которую
    меняет основа, — либо ставит границу, отбрасывающую решения основы до передачи."""
    rig = make(tmp_path)
    assert rig.run(button_data(), line=SEALED) == 0, f"переезд кнопкой не дошёл до done: {rig.kinds()}"
    call = rig.opener.calls_of("build")[0]
    assert call["button"] is True, "переезд кнопкой собран не следованием за основой"
    assert call["cut"] is None, "у переезда кнопкой граница cut"
    assert rig.dns.calls_of("put") == [], "переезд кнопкой менял запись, которую меняет основа"
    assert not any(k.startswith("record_") for k in rig.kinds()), f"шаги записи при переезде кнопкой: {rig.kinds()}"
    assert step_of(rig, "done").record_skipped is True, "done не говорит, что запись пропущена"


def test_a_button_move_puts_the_webhook_mark_without_waiting_for_a_record(tmp_path: Path) -> None:
    """Цена ошибки: при переезде кнопкой отметка «ставить вебхук» ждёт записи, которой процесс не меняет, — гость не
    ставит вебхук, бот основы молчит до срока захвата."""
    rig = make(tmp_path)
    assert rig.run(button_data(), line=SEALED) == 0
    puts = [c["name"] for c in rig.host.calls_of("guest_put")]
    assert puts == ["tg_take"], f"отметка вебхука при переезде кнопкой: {puts}"
    assert before(rig.order(), "host:take", "host:guest_put:tg_take"), "отметка вебхука раньше подъёма клона"


def test_the_zone_is_raised_after_the_store_and_the_webhook_mark_after_the_record_fact(tmp_path: Path) -> None:
    """Цена ошибки: клон поднимается до хранилища (гость стартует без базы) или отметка вебхука ложится до факта
    записи — гость забирает бота основы, пока пользователи ещё идут на основу."""
    rig = make(tmp_path)
    assert rig.run(code_data()) == 0
    order = rig.order()
    assert before(order, "host:store_mount", "host:take"), f"клон раньше хранилища: {order}"
    assert before(order, "opener:build", "host:take"), f"клон раньше базы гостя: {order}"
    assert before(order, "step:record_fact", "host:guest_put:tg_take"), f"отметка вебхука раньше факта: {order}"
    assert before(order, "host:guest_put:tg_take", "step:done"), f"done раньше отметки вебхука: {order}"


def test_the_clone_is_raised_from_the_vpn_part_of_the_package(tmp_path: Path) -> None:
    """Цена ошибки: клон поднимается не с интерфейсом основы (имя, порт, пиры) — устройства пользователей не
    подключаются к резерву, хотя запись указывает на него."""
    rig = make(tmp_path)
    assert rig.run(code_data()) == 0
    spec = rig.host.calls_of("take")[0]["spec"]
    want = VPN.ifaces[0]
    assert (spec.clone.name, spec.clone.addr, spec.clone.port) == (want.name, want.addr, want.port), \
        f"клон не с интерфейсом основы: {spec.clone!r}"
    assert [p.pub for p in spec.clone.peers] == [p.pub for p in want.peers], "пиры клона не пиры основы"
    assert list(spec.admin) == list(VPN.admin), "адреса администратора не из пакета"
    assert spec.channel_port == code_data().channel_port, "порт канала шлюзов не из входа"


def test_the_webhook_certificate_is_made_for_the_reserve_address(tmp_path: Path) -> None:
    """Цена ошибки: сертификат вебхука сделан не на адрес резерва — Telegram не доставляет обновления гостю, бот
    основы молчит у резерва."""
    rig = make(tmp_path)
    assert rig.run(code_data()) == 0
    assert rig.host.calls_of("webhook_cert") == [{"host": code_data().self_host}], "сертификат не на адрес резерва"


def test_the_record_is_set_to_this_server(tmp_path: Path) -> None:
    """Цена ошибки: запись меняется на чужой адрес — пользователи идут не туда."""
    rig = make(tmp_path)
    assert rig.run(code_data()) == 0
    put = rig.dns.calls_of("put")
    assert len(put) == 1 and put[0]["ip"] == TARGET, f"запись сменена не на этот сервер: {put}"
    try_ = step_of(rig, "record_try")
    assert try_.target == TARGET, f"намерение записи не на этот сервер: {try_!r}"


def test_a_given_k_opening_uses_the_dns_of_the_input(tmp_path: Path) -> None:
    """Цена ошибки: при открытии ключом основы процесс ищет конверт DNS в пакете (он под `M`, которого нет) —
    запись не меняется, пользователи остаются на мёртвой основе."""
    rig = make(tmp_path, dns_in_pkg=None)
    assert rig.run(given_data()) == 0, f"{rig.kinds()}"
    assert rig.seal.calls_of("open_dns") == [], "конверт DNS открывался без M"
    assert rig.dns.calls_of("put")[0]["conf"] == given_data().dns, "запись меняется не настройкой из входа"
