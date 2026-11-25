"""Сторона лидера кворума: лишение кворума сроком, старт, перезапуск, один голосующий, отъезд."""
from __future__ import annotations

from awgbot.agent.reserve.fsm.views import Fenced
from awgbot.agent.wire.quorum.words import QMemOk

from ._make import FENCED, ME, T, UNFENCED, make


def test_quorum_loss_fences_by_the_deadline_without_a_tick(tmp_path):
    """Цена ошибки: лишение ждёт очередного такта, и лидер пишет дольше, чем кандидату обещано цифрами."""
    rig = make(tmp_path).lead()
    assert rig.side.wait_s() == T.yes_window_s
    rig.shift(10)
    rig.side.due()
    assert rig.side.wait_s() == T.yes_window_s - 10 and rig.rules().count("T28") == 0
    rig.shift(T.yes_window_s - 10)
    rig.side.due()                                   # кворума не стало: пошёл срок лишения
    assert rig.state() == "leading" and rig.side.wait_s() == T.down_s
    rig.shift(T.down_s - 1)
    rig.side.due()
    assert rig.state() == "leading" and not rig.roles, "срок лишения ещё не пришёл"
    rig.shift(1)
    at = rig.clock.moment()
    rig.side.due()
    assert rig.state() == "fenced" and rig.roles == [("fenced", "fence_quorum")]
    assert rig.data().fenced == Fenced(since=at, told=True, start=False, hold=False)
    said = rig.told(FENCED)
    assert len(said) == 1 and dict(said[0].fields) == {"server": ME, "since": at, "yes": 0, "voters": 3}
    assert rig.side.wait_s() is None, "ограждённой машине без проб ждать нечего"


def test_start_fence_is_lifted_silently_by_the_first_quorum(tmp_path):
    """Цена ошибки: после каждого перезапуска администратор получает пару «огорожен — вернулся»."""
    rig = make(tmp_path).lead()
    rig.restart()
    assert rig.state() == "fenced" and rig.roles == [("fenced", "fence_start")]
    assert rig.data().fenced is not None and rig.data().fenced.start and not rig.data().fenced.told
    assert rig.side.tally() is None
    rig.side.tick()
    assert rig.side.tally() is not None, "машину после перезапуска заводит такт, а не только проба"
    assert rig.roles == [("fenced", "fence_start")]
    rig.see(*rig.voters())
    rig.side.tick()
    assert rig.state() == "leading" and rig.roles[-1] == ("holder", "unfence_start")
    assert not rig.told(FENCED) and not rig.told(UNFENCED)


def test_a_machine_made_on_the_run_is_fenced_by_its_first_tick_once(tmp_path):
    """Цена ошибки: кворум включился, а лидер пишет без единого голоса — либо ограждение ставится каждым тактом."""
    rig = make(tmp_path).up()
    assert rig.state() == "leading" and not rig.roles
    rig.side.tick()
    assert rig.state() == "fenced" and rig.roles == [("fenced", "fence_start")]
    rig.side.tick()
    rig.side.tick()
    assert rig.roles == [("fenced", "fence_start")] and rig.rules().count("T26") == 1


def test_a_machine_made_by_a_probe_is_fenced_by_the_first_tick_without_quorum(tmp_path):
    rig = make(tmp_path).up()
    rig.restart(start=False)
    assert rig.side.tally() is None
    assert rig.see("b")[0] is not None, "машину завела проба"
    assert rig.side.tally() is not None and not rig.roles
    rig.side.tick()
    assert rig.state() == "fenced" and rig.roles == [("fenced", "fence_start")]
    rig.side.tick()
    assert rig.rules().count("T26") == 1


def test_a_machine_made_by_probes_with_quorum_gathered_is_never_fenced(tmp_path):
    """Цена ошибки: первый такт огораживает лидера, у которого большинство «да» уже есть."""
    rig = make(tmp_path).up()
    rig.restart(start=False)
    rig.see(*rig.voters())
    rig.side.tick()
    rig.side.tick()
    assert rig.state() == "leading" and not rig.roles
    assert not {"T26", "T29a", "T29b"} & set(rig.rules())
    assert rig.see("b")[0].r == "lead"


def test_restart_under_a_told_fence_keeps_the_episode(tmp_path):
    """Цена ошибки: перезапуск огороженного лидера говорит об ограждении второй раз и теряет его начало."""
    rig = make(tmp_path).lead().lose()
    since = rig.data().fenced.since
    rig.shift(40)
    rig.restart()
    rig.side.tick()
    assert rig.see("b")[0].r == "fenced", "машина ограждена с первого такта"
    rig.shift(40)
    rig.side.tick()
    assert len(rig.told(FENCED)) == 1 and rig.data().fenced == Fenced(since=since, told=True, start=False, hold=False)
    assert rig.roles == [("fenced", "fence_quorum")]
    rig.see(*rig.voters())
    rig.side.tick()
    assert rig.state() == "leading" and rig.roles[-1] == ("holder", "unfence_quorum")
    back = rig.told(UNFENCED)
    assert len(back) == 1 and (back[0].fields["yes"], back[0].fields["voters"]) == (3, 3)


def test_a_single_voter_never_fences(tmp_path):
    """Цена ошибки: сервер без шлюзов останавливается от молчания одного второго сервера."""
    rig = make(tmp_path, gateways=()).up()
    assert rig.voters() == ("b",)
    rig.see("b")
    rig.side.tick()
    rig.shift(T.yes_window_s + T.down_s + 60)
    assert rig.side.wait_s() is None
    rig.side.due()
    rig.side.tick()
    assert rig.state() == "leading" and not rig.roles and not rig.told(FENCED)


def test_a_standing_fence_is_lifted_when_one_voter_is_left(tmp_path):
    rig = make(tmp_path).lead().lose()
    rig.gateways()
    rig.qk = None
    rig.side.tick()
    mine = rig.data().mine
    assert mine.members == ("a", "b") and rig.side.pending()
    assert rig.side.word_in(QMemOk(mine.l, mine.g))
    rig.side.tick()
    assert rig.state() == "leading" and rig.data().fenced is None
    assert rig.roles == [("fenced", "fence_quorum"), ("holder", "unfence_quorum")]


def test_away_holds_the_step_and_adopts_nothing(tmp_path):
    """Цена ошибки: ответчик в отъезде огораживает журнал, который держит машина отъезда, или следует за пробой."""
    rig = make(tmp_path).lead()
    epoch = rig.jrn.epoch
    rig.put("out", state="away")
    rig.side.tick()
    reply = rig.see("b", e=epoch + 5)[0]
    assert reply is not None and reply.r == "follow"
    assert rig.data().adopted is None and rig.jrn.epoch == epoch
    rig.shift(T.yes_window_s + T.down_s + 60)
    assert rig.side.wait_s() is None
    rig.side.due()
    rig.side.tick()
    assert rig.state() == "leading" and not rig.roles and not rig.told(FENCED)


def test_no_leader_event_on_the_way_out(tmp_path):
    """Цена ошибки: сказанная ничья закрывается исходом «остались» посреди переезда."""
    rig = make(tmp_path).lead()
    events = len(rig.kernel.conn().execute("SELECT 1 FROM rsv_trace WHERE event = 'tick:quorum_leader'").fetchall())
    for step in ("pointing", "handing", "confirming"):
        rig.put("out", state=step)
        rig.shift(100)
        rig.side.tick()
    assert rig.state() == "leading" and not rig.roles
    after = len(rig.kernel.conn().execute("SELECT 1 FROM rsv_trace WHERE event = 'tick:quorum_leader'").fetchall())
    assert after == events


def test_a_side_made_away_is_fenced_down_s_after_the_return(tmp_path):
    """Цена ошибки: вернувшийся домой лидер без кворума пишет без срока — машина, созданная в отъезде, молчит."""
    rig = make(tmp_path).lead()
    rig.put("out", state="away")
    rig.restart()
    rig.side.tick()
    assert not rig.roles
    rig.shift(200)
    rig.put("out", state="home")
    rig.side.tick()
    assert rig.state() == "leading" and rig.side.wait_s() == T.down_s
    rig.shift(T.down_s - 1)
    rig.side.due()
    assert not rig.roles
    rig.shift(1)
    rig.side.due()
    assert rig.state() == "fenced" and rig.roles == [("fenced", "fence_quorum")]


def test_write_right_given_past_the_rule_is_lost_down_s_later(tmp_path):
    """Цена ошибки: право записи вернули рычагом, машина осталась ограждённой — и лишения нет до своего кворума."""
    rig = make(tmp_path).lead().lose()
    rig.shift(100)
    rig.put("jrn_meta", role="holder", holder="self", fence=())
    rig.side.tick()
    assert rig.state() == "leading" and rig.data().fenced is None and rig.roles == [("fenced", "fence_quorum")]
    assert rig.side.wait_s() == T.down_s
    rig.shift(T.down_s - 1)
    rig.side.due()
    assert rig.state() == "leading"
    rig.shift(1)
    rig.side.due()
    assert rig.state() == "fenced" and rig.roles[-1] == ("fenced", "fence_quorum") and len(rig.told(FENCED)) == 2


def test_a_single_voter_machine_holds_no_fence(tmp_path):
    """Цена ошибки: ответчик сервера без шлюзов называет себя ограждённым, а срок лишения после первого шлюза идёт
    не от пропажи кворума."""
    rig = make(tmp_path, gateways=()).up()
    assert rig.see("b")[0].r == "lead"


def _first_gateway(rig):
    """Первый шлюз вошёл в состав: предложение и подтверждение второй стороны."""
    rig.gateways(1)
    rig.poly()
    rig.side.tick()
    mine = rig.data().mine
    assert mine.members == ("a", "b", "a1") and rig.side.pending()
    assert rig.side.word_in(QMemOk(mine.l, mine.g))
    assert rig.voters() == ("b", "a1")


def test_the_first_gateway_does_not_fence_a_leader_the_peer_sees(tmp_path):
    """Цена ошибки: включение голосования первым шлюзом останавливает запись на исправной паре."""
    rig = make(tmp_path, gateways=()).up()
    rig.shift(600)
    rig.see("b")
    _first_gateway(rig)
    rig.side.tick()
    assert rig.state() == "leading" and not rig.roles and "T26" not in rig.rules()
    assert rig.side.wait_s() == T.yes_window_s


def test_the_first_gateway_fences_at_once_a_leader_nobody_sees(tmp_path):
    """Машина при росте числа голосующих не пересоздаётся (как в 4.2.0): срок лишения идёт от пропажи кворума, а не
    от вступления состава в силу. Цена ошибки: сервер, которого не видит никто, пишет ещё срок лишения либо
    огораживается молча «стартом»."""
    rig = make(tmp_path, gateways=()).up()
    rig.see("b")
    rig.shift(T.yes_window_s + T.down_s + 60)
    _first_gateway(rig)
    rig.side.tick()
    assert rig.state() == "fenced" and rig.roles == [("fenced", "fence_quorum")]
    said = rig.told(FENCED)
    assert len(said) == 1 and (said[0].fields["yes"], said[0].fields["voters"]) == (0, 2)


def test_a_machine_that_left_before_its_first_tick_is_not_fenced_by_start_on_return(tmp_path):
    """Цена ошибки: вернувшийся домой сервер огораживается «стартом», хотя журнал ему передан возвратом."""
    rig = make(tmp_path).up()
    rig.restart(start=False)
    rig.see("b")                                     # машину завела проба: первого такта дома ещё не было
    rig.put("out", state="pointing")                 # уход начат и сорван: события такта в отъезде не было
    rig.side.tick()
    rig.shift(200)
    rig.put("out", state="home")
    rig.side.tick()
    assert rig.state() == "leading" and not rig.roles and "T26" not in rig.rules()
    assert rig.side.wait_s() == T.down_s


def test_a_journal_fenced_for_its_own_reason_fences_the_machine(tmp_path):
    """Цена ошибки: журнал записи не даёт, а ответчик называет сервер лидером с правом записи."""
    rig = make(tmp_path).lead()
    rig.put("jrn_meta", role="fenced", fence=("code",))
    rig.side.tick()
    assert rig.see("b")[0].r == "fenced" and rig.data().fenced is None and not rig.roles


def test_untold_start_fence_waits_for_unheard_voters(tmp_path):
    """Цена ошибки: после перезапуска «без кворума» говорится раньше, чем голосующие, пережидавшие плановую паузу
    лидера, прислали первую пробу."""
    rig = make(tmp_path).lead()
    rig.restart()
    wait = max(T.down_s, T.yes_window_s)
    assert T.start_quiet_s > wait + 1
    rig.shift(wait + 1)
    rig.side.tick()
    assert not rig.told(FENCED), "никто из голосующих ещё не слышан: большинство возможно"
    rig.shift(T.start_quiet_s - wait)
    rig.side.tick()
    fenced = rig.data().fenced
    assert len(rig.told(FENCED)) == 1 and fenced.told and fenced.start
