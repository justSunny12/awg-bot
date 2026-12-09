"""Выход наружу: сначала улики обратного трафика, потом проба; проба в простое — редкая и со сдвигом; порт
`notify.mail.Egress` — живая проба перед письмом.

Цена ошибки: проба каждым тактом — четыре с лишним сотни одинаковых соединений в сутки с адреса локальной сети,
маячок; без вычета байт канала ответы серверу «доказывают» мёртвый путь, а фиды выглядят спросом без ответа и
гонят пробу каждым тактом; перезапуск линка принят за улику — мёртвый выход нарисован живым; проба дольше 3 с на
цель — такт и письмо висят на чужой сети.
"""
from __future__ import annotations

from awgbot.agent.gw.mon.model import EGRESS_PROBE_S

from ._make import ARMED, STEP, ack, check, egress_port, mon_stand, tick, ticks

OVERHEAD = 1152                         # накладные линка на дюжину сегментов канала — меньше порога улики


def _state(st):
    return st.api.state()


def _by(h) -> str:
    """Чем доказан выход наружу — по пояснению проверки `egress` замера процесса: трафиком, пробой (с мс; вердикт
    из кэша — мс последней пробы) либо ничем (проба не прошла)."""
    note = check(h.checks, "egress").note
    return {"by_traffic": "traffic", "by_probe": "probe"}.get(note.code, note.code) if note is not None else "none"


def test_the_first_tick_takes_the_base_by_a_probe(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    got = _state(st)
    assert scene.net.rounds() > 0, "базу без улик не сняла проба"
    line = check(got.checks, "egress")
    assert got.egress_ok is True and line.ok is True and line.note is not None and line.note.code == "by_probe"
    assert line.note.number is not None and line.note.number >= 0


def test_return_traffic_proves_the_path_and_costs_no_probe(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    before = scene.net.rounds()
    scene.tx += STEP
    tick(st, scene)
    got = _state(st)
    assert scene.net.rounds() == before, "проба пошла там, где путь доказан трафиком"
    assert (got.egress_ok, _by(got)) == (True, "traffic")
    line = check(got.checks, "egress")
    assert line.ok is True and line.note is not None and line.note.code == "by_traffic"
    assert line.note.number is None, "у улики трафика нет миллисекунд"


def test_return_traffic_outweighs_a_failed_probe(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.net.ok = False
    tick(st, scene)
    assert _state(st).egress_ok is False
    before = scene.net.rounds()
    scene.tx += STEP
    tick(st, scene)
    got = _state(st)
    assert scene.net.rounds() == before
    assert (got.egress_ok, _by(got)) == (True, "traffic"), "улика не подняла вердикт"


def test_demand_without_answers_is_probed_every_tick(tmp_path):
    """Пользователи шлют в линк, обратно тихо — экономить на пробах нельзя: отказ виден в прежний срок."""
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    scene.net.ok = False
    seen = []
    for _ in range(3):
        before = scene.net.rounds()
        scene.rx += STEP
        tick(st, scene)
        seen.append(scene.net.rounds() > before)
    assert seen == [True, True, True], "спрос без ответа проверен не каждым тактом"
    got = _state(st)
    assert (got.egress_ok, _by(got)) == (False, "none")


def test_an_idle_link_lives_by_the_cached_verdict_and_is_probed_rarely(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    base = scene.net.rounds()
    scene.net.ok = False                                    # следующая проба, когда дойдёт дело, скажет «лежит»
    ticks(st, scene, 2)                                     # шесть минут простоя — меньше половины окна 3 мин × 4
    got = _state(st)
    assert scene.net.rounds() == base, "в простое проба пошла раньше окна"
    assert (got.egress_ok, _by(got)) == (True, "probe"), "между пробами вердикт перевернулся сам"
    tick(st, scene, minutes=30)                             # окно вышло при любом сдвиге
    assert scene.net.rounds() > base, "по истечении окна проба так и не пошла"
    assert _state(st).egress_ok is False, "отказ пробы не виден"


def test_the_idle_window_is_spread_not_a_metronome(tmp_path):
    """Окно простоя разбрасывается: при нижней доле разброса проб за те же 18 минут больше, чем при верхней."""
    counts = []
    for i, factor in enumerate((0.0, 1.0)):
        st, scene = mon_stand(tmp_path / f"s{i}")
        scene.spread.factor = factor
        tick(st, scene)
        ticks(st, scene, 6)
        counts.append(scene.net.rounds())
    assert counts[0] > counts[1], f"окно простоя не зависит от разброса: {counts}"


def test_a_zero_idle_multiplier_brings_the_probe_back_to_every_tick(tmp_path):
    st, scene = mon_stand(tmp_path, settings={"app.gateway.egress_idle_multiplier": 0})
    seen = []
    for _ in range(4):
        before = scene.net.rounds()
        tick(st, scene)
        seen.append(scene.net.rounds() > before)
    assert seen == [True] * 4 and _by(_state(st)) == "probe"


def test_counters_going_backwards_are_a_link_restart_not_evidence(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.tx = 10 * STEP
    tick(st, scene)                                         # база пробой
    scene.tx += STEP
    tick(st, scene)                                         # улика
    before = scene.net.rounds()
    scene.rx = scene.tx = 0                                 # линк подняли заново
    tick(st, scene)
    got = _state(st)
    assert scene.net.rounds() > before, "после сброса счётчиков базу не сняла проба"
    assert _by(got) == "probe"


def test_channel_answers_do_not_paint_a_dead_path_green(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    scene.net.ok = False
    scene.rx += STEP
    tick(st, scene)                                         # спрос без ответа → проба → «лежит»
    assert _state(st).egress_ok is False
    for _ in range(3):
        scene.ch_tx += STEP                                 # снимки и ответы серверу тем же линком
        scene.tx += STEP + OVERHEAD
        scene.rx += OVERHEAD
        tick(st, scene)
        got = _state(st)
        assert got.egress_ok is False and _by(got) != "traffic", "байты канала приняты за ответы пользователям"


def test_feeds_over_the_channel_are_not_client_demand(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    base = scene.net.rounds()
    for _ in range(3):
        scene.ch_rx += STEP                                 # фиды с сервера тем же линком
        scene.rx += STEP + OVERHEAD
        scene.tx += OVERHEAD
        tick(st, scene)
    assert scene.net.rounds() == base, "фиды канала приняты за спрос пользователей — проба каждым тактом"
    assert _state(st).egress_ok is True


def test_client_traffic_on_top_of_the_channel_still_counts(tmp_path):
    st, scene = mon_stand(tmp_path)
    tick(st, scene)
    scene.net.ok = False
    scene.rx += STEP
    tick(st, scene)
    before = scene.net.rounds()
    scene.ch_tx += STEP
    scene.tx += 2 * STEP
    tick(st, scene)
    got = _state(st)
    assert scene.net.rounds() == before and (got.egress_ok, _by(got)) == (True, "traffic")


def test_the_probe_goes_to_the_configured_targets_and_port_within_three_seconds(tmp_path):
    targets = ("192.0.2.1", "198.51.100.1")
    st, scene = mon_stand(tmp_path, settings={"app.gateway.egress_targets": targets, "app.gateway.egress_port": 5353})
    tick(st, scene)
    assert scene.net.calls, "проба не пошла"
    assert {h for h, _, _ in scene.net.calls} <= set(targets)
    assert {p for _, p, _ in scene.net.calls} == {5353}
    assert all(0 < t <= EGRESS_PROBE_S for _, _, t in scene.net.calls), "срок пробы на цель больше 3 с"


def test_one_answering_target_is_enough(tmp_path):
    targets = ("192.0.2.1", "198.51.100.1")
    st, scene = mon_stand(tmp_path, settings={"app.gateway.egress_targets": targets})
    scene.net.ok = False
    scene.net.answers["198.51.100.1"] = 12.0
    tick(st, scene)
    assert _state(st).egress_ok is True


def test_the_egress_alarm_clears_by_return_traffic(tmp_path):
    """Обратный трафик пошёл — путь жив: висящая тревога «не выходит наружу» врала бы о сломанном РФ-доступе."""
    st, scene = mon_stand(tmp_path, settings={"app.gateway.egress_idle_multiplier": 0})
    tick(st, scene)
    st.events.clear()
    scene.net.ok = False
    ticks(st, scene, 2)
    (alarm,) = st.events.of("evt_gateway_uplink_down")
    ack(st, ARMED, alarm.kind, "", dict(alarm.fields))
    st.events.clear()
    before = scene.net.rounds()
    for _ in range(2):
        scene.tx += STEP
        tick(st, scene)
    assert [k for k, _ in st.events.kinds()] == ["evt_gateway_uplink_up"]
    assert scene.net.rounds() == before, "отбой по улике всё равно потребовал пробы"


# ── порт `notify.mail.Egress` ────────────────────────────────────────────────

def test_the_mail_port_probes_live_on_every_ask(tmp_path):
    st, scene = mon_stand(tmp_path)
    port = egress_port(st)
    assert port.ready() is True
    first = scene.net.rounds()
    assert first > 0, "письмо пошло без пробы выхода наружу"
    scene.net.ok = False
    assert port.ready() is False, "выхода нет, а письмо пробуется"
    assert scene.net.rounds() > first, "второй вопрос взял прошлый ответ вместо живой пробы"


def test_the_mail_port_probes_the_configured_targets_and_one_answer_is_enough(tmp_path):
    targets = ("192.0.2.1", "198.51.100.1")
    st, scene = mon_stand(tmp_path, settings={"app.gateway.egress_targets": targets, "app.gateway.egress_port": 5353})
    scene.net.ok = False
    scene.net.answers["192.0.2.1"] = 9.0
    assert egress_port(st).ready() is True
    assert {h for h, _, _ in scene.net.calls} <= set(targets) and {p for _, p, _ in scene.net.calls} == {5353}
    assert all(0 < t <= EGRESS_PROBE_S for _, _, t in scene.net.calls)


def test_the_mail_port_moves_no_series(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.net.ok = False
    for _ in range(5):
        egress_port(st).ready()
    assert st.events.kinds() == [], "проба перед письмом подняла тревогу"



# ── счётчики линка не прочитаны ──────────────────────────────────────────────

def _unread_link(scene) -> None:
    """Служба хоста не ответила: обход отдаёт рукопожатие «не узнать» и нули вместо счётчиков."""
    scene.link_state = "unknown"
    scene.saved = (scene.rx, scene.tx)
    scene.rx = scene.tx = 0


def _read_link(scene) -> None:
    scene.link_state = "alive"
    scene.rx, scene.tx = scene.saved


def test_unread_link_counters_are_no_evidence_for_the_next_tick(tmp_path):
    """Такт без счётчиков не кормит улики нулями: иначе следующий такт счёл бы рост от нуля до настоящих счётчиков
    «выход доказан трафиком», и лежащий выход получил бы ложную норму."""
    st, scene = mon_stand(tmp_path, settings={"app.gateway.egress_idle_multiplier": 0})
    scene.rx = scene.tx = 10 * STEP
    scene.net.ok = False
    tick(st, scene)
    assert _state(st).egress_ok is False
    _unread_link(scene)
    tick(st, scene)
    _read_link(scene)
    tick(st, scene)
    got = _state(st)
    assert _by(got) != "traffic" and got.egress_ok is False, \
        f"нули непрочитанного такта стали уликой: {got.egress_ok}, {_by(got)}"


def test_an_unread_tick_keeps_the_last_verdict_and_costs_no_probe(tmp_path):
    st, scene = mon_stand(tmp_path)
    scene.tx = 10 * STEP
    tick(st, scene)
    base = scene.net.rounds()
    _unread_link(scene)
    tick(st, scene)
    got = _state(st)
    assert scene.net.rounds() == base, "такт без счётчиков ушёл пробой"
    assert (got.egress_ok, _by(got)) == (True, "probe")


def test_an_unread_first_tick_is_measured_by_a_probe(tmp_path):
    st, scene = mon_stand(tmp_path)
    _unread_link(scene)
    scene.net.ok = False
    tick(st, scene)
    got = _state(st)
    assert scene.net.rounds() == 1 and (got.egress_ok, _by(got)) == (False, "none")
