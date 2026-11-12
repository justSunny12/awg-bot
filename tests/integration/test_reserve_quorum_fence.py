"""Правило лидера кворума с действиями (domain/services/reserve/quorum/leader.py,
fence.py): старт без права записи до
первого большинства «да», лишение кворума через `jrn_fence` (Т-К7 без звука
один раз на эпизод, отметка `rsv_qlog.fenced`), возврат через `jrn_unfence`
после окна U (Т-К8), принятие чужой эпохи по пробе и по `qstate`
(`jrn_adopt`), снятие ограждения при выключенном кворуме, роль основы в `home` у линии с
кворумом — только по факту.

Мир — основа «Alpha» в `home` в паре с «Beta» (tests/integration/_reserve_move.py),
своя линия `a` с составом a, b, a1, a2 (голосующих у лидера три: b, a1, a2;
«да» ≥ v/2 — от двух). Включённость кворума (ключи у всех держателей,
подтверждения) — подмена одного предиката `reserve_quorum_active`: её собирают
тесты этапа ключей. Пробы — настоящие датаграммы `Probe` на ответчик с адресов
зондов узлов; часы правила лидера — модельные.

Цена ошибки: лидер без большинства продолжает писать решения — при переезде
по точкам у пользователей два бота с расходящимися базами; лидер, не
вернувшийся к записи, — бот молчит пользователям, хотя его все видят; Т-К7 на
каждый такт — шум у админа, Т-К8 после старта — ложная тревога «кворум
вернулся», хотя его не теряли; принятая по пробе чужая эпоха, которую тут же
снимает страховка такта, — два писателя под разными эпохами; гость, которому
эпоху дали решением о переезде, ждёт «да» основы и её шлюзов — после открытия
по аварийному коду у основы нет ни записи, ни бота, пока её шлюзы молчат.
"""
from __future__ import annotations

import types

import pytest

from awgbot.common import config, settings
from awgbot.domain.services.reserve.quorum import fence as fence_mod
from awgbot.domain.services.reserve.quorum import leader as leader_mod
from awgbot.util import probenet
from awgbot.util.quorum.probe import Info, Probe, Reply

from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv

MEMBERS = ["a", "b", "a1", "a2"]
W = 40              # окно «да»
T_DOWN = 20
U = 30


class _Q:
    """Сценарий лидера: модельные часы, пробы голосующих, такт."""

    def __init__(self, svc, monkeypatch):
        self.s = svc
        self.t = 50_000.0
        self.seq = 0
        ns = types.SimpleNamespace(monotonic=lambda: self.t)
        monkeypatch.setattr(leader_mod, "time", ns)
        monkeypatch.setattr(fence_mod, "time", ns)
        self.active = True
        monkeypatch.setattr(svc, "reserve_quorum_active", lambda: self.active)
        # выключенный кворум — структурно (шлюз снят): «только ключи/состав» ограждение не снимает
        monkeypatch.setattr(svc, "reserve_quorum_off_reasons", lambda: [] if self.active else ["no_gateways"])
        monkeypatch.setattr(svc, "_quorum_info", lambda: Info(hs=3, flow=True, at=""))
        svc.rsv_update("rsv_quorum", active={"l": "a", "g": 1, "members": list(MEMBERS)},
                       mine={"l": "a", "g": 1, "members": list(MEMBERS)})

    def advance(self, s: float) -> None:
        self.t += float(s)

    def probe(self, node: str, w: str = "see", e: int | None = None, l: str = "a") -> bytes | None:
        self.seq += 1
        e = self.s.reserve_quorum_epoch() if e is None else e
        p = Probe(l, 1, node, int(e), w, self.seq)
        return self.s.reserve_quorum_probe_in(p.encode(), probenet.node_addr(l, node))

    def tick(self) -> list[tuple]:
        return self.s.reserve_quorum_leader_tick(self.t)

    def meta(self) -> tuple[str, str, int]:
        m = self.s.db.jrn_meta()
        return m["holder"], m["role"], int(m["epoch"])

    def fenced_mark(self) -> dict:
        return dict(self.s.rsv_get("rsv_qlog").get("fenced") or {})


def _notes(actions, q) -> list:
    """Сказанное с прошлого вызова: уведомления из действий и события, выпущенные в очередь (забираются)."""
    out = []
    for a in actions or []:
        if a and a[0] == "notify":
            out += list(a[1])
    return out + eventkit.take(q.s)


@pytest.fixture()
def q(mv, monkeypatch):
    return _Q(mv.svc, monkeypatch)


def _lead(q) -> None:
    """Старт и первое большинство — лидер пишет."""
    q.tick()
    q.probe("b")
    q.probe("a1")
    q.tick()
    assert q.meta()[:2] == ("self", "holder"), "подготовка: лидер не вернулся к записи после старта"


def _fence(q) -> list[tuple]:
    """Голоса пропали дольше W + T_down — лишение кворума; действия такта лишения."""
    q.advance(W + 1)
    assert q.tick() == [], "лишение раньше T_down"
    q.advance(T_DOWN)
    return q.tick()


# ── старт ───────────────────────────────────────────────────────────────────

def test_a_starting_leader_writes_nothing_until_the_first_majority_of_yes(q):
    """За время, пока лидера не было, кандидат мог
    забрать пользователей — первые секунды без права записи."""
    acts = q.tick()
    assert q.meta()[:2] == ("self", "follower"), "старт лидера оставил право записи до первых «да»"
    assert "старт" in q.s.db.jrn_meta()["why"], q.s.db.jrn_meta()["why"]
    assert q.s.reserve_quorum_fenced(), "загородка бота не знает, что лидер без права записи"
    assert _notes(acts, q) == [], "старт лидера — не повод для Т-К7"
    assert q.fenced_mark().get("start") is True and q.fenced_mark().get("on") is True


def test_the_first_majority_after_start_unfences_without_the_u_window_and_says_nothing(q):
    q.tick()
    q.probe("b")
    q.probe("a1")
    acts = q.tick()                                       # тот же момент: окна U нет
    assert q.meta()[:2] == ("self", "holder"), "первое большинство после старта ждёт окно U"
    assert not q.s.reserve_quorum_fenced()
    assert _notes(acts, q) == [], "Т-К8 после старта: кворум не теряли — «вернулся» ложь"
    assert q.fenced_mark().get("on") is False


def test_one_yes_of_three_is_not_a_majority_at_start(q):
    q.tick()
    q.probe("b")
    q.tick()
    assert q.meta()[:2] == ("self", "follower"), "одно «да» из трёх сняло ограждение старта"


# ── лишение кворума ─────────────────────────────────────────────────────────

def test_losing_the_majority_longer_than_t_down_fences_and_tells_the_admin_silently_once(q):
    _lead(q)
    acts = _fence(q)
    assert q.meta()[:2] == ("self", "follower"), "лидер без большинства дольше T_down пишет решения"
    assert q.meta()[2] == q.s.reserve_quorum_epoch() and q.s.reserve_quorum_fenced()
    notes = _notes(acts, q)
    assert [(n.kind, n.role, n.pid) for n in notes] == [(ev.evt_reserveQuorum_fenced, "admin", 0)], notes
    assert notes[0].urgency == "silent", "Т-К7 со звуком — решение 7: без звука"
    mark = q.fenced_mark()
    assert mark.get("on") and mark.get("since") and mark.get("told"), mark
    assert notes[0].fields == {"server": str(config.SERVER_NAME), "yes": 0, "voters": 3, "since": mark["since"]}
    # повтор решения в том же эпизоде — без второго Т-К7
    again = q.s.reserve_quorum_fence_apply("fence", q.s._qleader)
    assert _notes(again, q) == [], "Т-К7 второй раз в том же эпизоде"
    assert _notes(q.tick(), q) == [], "такт после лишения повторил Т-К7"


def test_a_single_yes_does_not_keep_the_leader(q):
    _lead(q)
    q.advance(W + 1)
    q.probe("a2")                                        # одно «да» из трёх — меньше половины
    q.tick()
    q.advance(T_DOWN)
    q.probe("a2")
    q.tick()
    assert q.meta()[:2] == ("self", "follower"), "одно «да» из трёх удержало лидера"


def test_majority_back_longer_than_u_unfences_and_tells_t_k8(q):
    _lead(q)
    _fence(q)
    eventkit.take(q.s)                                    # Т-К7 лишения — не предмет этого теста
    q.probe("b")
    q.probe("a1")
    assert _notes(q.tick(), q) == []
    q.advance(U - 5)
    q.probe("b")
    q.probe("a1")
    q.tick()
    assert q.meta()[:2] == ("self", "follower"), "возврат к записи раньше окна U"
    q.advance(5)
    q.probe("b")
    q.probe("a1")
    acts = q.tick()
    assert q.meta()[:2] == ("self", "holder"), "большинство «да» дольше U не вернуло право записи"
    assert not q.s.reserve_quorum_fenced()
    notes = _notes(acts, q)
    assert [(n.kind, n.role, n.urgency) for n in notes] == [(ev.evt_reserveQuorum_unfenced, "admin", "silent")], notes
    assert notes[0].fields == {"server": str(config.SERVER_NAME), "yes": 2, "voters": 3}
    assert q.fenced_mark().get("on") is False and q.fenced_mark().get("until")


def test_a_new_episode_after_the_return_tells_t_k7_again(q):
    _lead(q)
    _fence(q)
    for _ in range(2):
        q.probe("b")
        q.probe("a1")
        q.tick()
        q.advance(U)
    q.probe("b")
    q.probe("a1")
    q.tick()
    assert q.meta()[:2] == ("self", "holder")
    first_since = q.fenced_mark().get("since")
    eventkit.take(q.s)                                    # Т-К7 и Т-К8 первого эпизода
    acts = _fence(q)
    assert [n.kind for n in _notes(acts, q)] == [ev.evt_reserveQuorum_fenced], "Т-К7 второго эпизода не пришёл"
    assert q.fenced_mark().get("on") is True and q.fenced_mark().get("told") is True
    assert q.fenced_mark().get("since") >= first_since


def test_held_yes_is_not_counted_for_the_return(q):
    """Взгляд `held` (обязательство «нет») лидер не
    считает — иначе отдавшие «нет» вернули бы его к записи при новом держателе."""
    _lead(q)
    _fence(q)
    for _ in range(3):
        q.probe("b", "held")
        q.probe("a1", "held")
        q.tick()
        q.advance(U)
    assert q.meta()[:2] == ("self", "follower"), "«да» под обязательством вернули лидера к записи"


# ── без решений ─────────────────────────────────────────────────────────────

def test_a_leftover_act_off_in_the_settings_still_fences(q):
    """Ключа `quorum.act` больше нет: `false`, оставшийся в чьём-то reserve.yaml
    (перенесён из app.yaml), не читается — лидер без большинства дольше T_down лишён
    права записи."""
    settings.set_value("reserve.quorum.act", False)
    _lead(q)
    acts = _fence(q)
    assert q.meta()[:2] == ("self", "follower"), "прежний act=false оставил лидеру право записи без кворума"
    assert len(_notes(acts, q)) == 1 and q.s.reserve_quorum_fenced()


def _solo(q) -> None:
    """Состав из двух серверов: голосующий у лидера `a` — только `b` (v = 1)."""
    q.s.rsv_update("rsv_quorum", active={"l": "a", "g": 1, "members": ["a", "b"]},
                   mine={"l": "a", "g": 1, "members": ["a", "b"]})


def test_with_v_1_the_leader_is_never_fenced_and_the_journal_stays(q):
    """Голосует только второй сервер: судьбу сервера один голос не решает —
    ни старта без права записи, ни лишения кворума при «да» 0 из 1, журнал
    (держатель, роль, эпоха) не трогается; счёт для карточки идёт."""
    _solo(q)
    before = q.meta()
    acts = q.tick()
    assert q.meta() == before, f"v = 1: старт лидера тронул журнал: {q.meta()}"
    q.probe("b")
    q.tick()
    assert q.s.reserve_quorum_count()["y"] == 1 and q.s.reserve_quorum_count()["v"] == 1, q.s.reserve_quorum_count()
    for _ in range(10):                                   # 10 × (W + T_down) без единого «да»
        q.advance(W + T_DOWN)
        acts += q.tick()
    assert q.meta() == before, f"v = 1: «да» 0 из 1 лишило лидера записи: {q.meta()}"
    assert not q.s.reserve_quorum_fenced() and _notes(acts, q) == [], "v = 1: ограждение или Т-К7"
    c = q.s.reserve_quorum_count()
    assert (c["y"], c["v"]) == (0, 1), f"карточке не «0 из 1»: {c}"


def test_shrinking_to_v_1_lifts_a_fence_of_the_old_composition(q):
    _lead(q)
    _fence(q)
    assert q.meta()[:2] == ("self", "follower")
    _solo(q)
    q.tick()
    q.tick()
    assert not q.s.reserve_quorum_fenced(), "при v = 1 ограждение прежнего состава осталось"



def test_the_quorum_switched_off_while_fenced_lifts_the_fence(q):
    """Лидер без голосующих решений не лишается: выключенный кворум (шлюз снят,
    состав распался) не должен оставить бота без права записи навсегда."""
    _lead(q)
    _fence(q)
    q.active = False
    q.tick()
    assert q.meta()[:2] == ("self", "holder"), "кворум выключен, а ограждение осталось"
    assert not q.s.reserve_quorum_fenced() and q.fenced_mark().get("on") is False


def test_the_tick_insurance_does_not_lift_the_quorum_fence(q):
    """Правило «пользователи здесь → держатель»
    снимало бы ограждение на каждом такте."""
    _lead(q)
    _fence(q)
    q.s.reserve_epoch_sync()
    q.s.reserve_epoch_check()
    assert q.meta()[:2] == ("self", "follower"), "страховка такта сняла ограждение кворума"


def test_unfence_if_off_leaves_a_follower_of_the_peer_alone(q):
    """Ограждение — только `self` + `follower`; следование за чужой эпохой
    снятие ограждения не трогает."""
    q.s.db.jrn_adopt(5, why="тест: эпоха у второй стороны")
    q.s.rsv_update("rsv_qlog", fenced={"on": True, "since": "2026-10-30T10:00:00+03:00"})
    q.active = False
    q.tick()
    assert q.meta() == ("peer", "follower", 5), "снятие ограждения перевело следующего в держатели"


# ── чужая эпоха ─────────────────────────────────────────────────────────────

def test_a_probe_with_a_larger_epoch_adopts_it_and_still_gets_a_reply(q):
    """Голосующий узнал от кандидата `qtake{e}` эпоху e + 1 — прежний лидер
    принимает её без приращения (`jrn_adopt`), следует; ответ уходит, иначе
    голосующий сочтёт лидера мёртвым."""
    _lead(q)
    e = q.s.reserve_quorum_epoch()
    raw = q.probe("a1", e=e + 1)
    assert raw is not None, "проба с эпохой больше — без ответа"
    r = Reply.parse(raw)
    assert r is not None and r.e == e + 1, "ответ несёт прежнюю эпоху: голосующий не узнает, что лидер принял новую"
    assert q.meta() == ("peer", "follower", e + 1), "эпоха больше моей не принята"
    assert not q.s.reserve_quorum_fenced(), "следующий — не лишённый кворума: держатель не я"


def test_an_adopted_epoch_survives_the_tick_insurance(q):
    """Принятая по пробе эпоха — факт (следование в `home` —
    по эпохе больше своей). Страховка такта, вернувшая держателя `self` с
    приращением, дала бы второго писателя рядом с кандидатом, забравшим
    пользователей."""
    _lead(q)
    e = q.s.reserve_quorum_epoch()
    q.probe("a1", e=e + 1)
    q.s.reserve_epoch_check()
    assert q.meta() == ("peer", "follower", e + 1), "страховка такта сняла принятую по пробе эпоху"


def test_a_probe_with_a_larger_epoch_is_adopted_despite_a_leftover_act_off(q):
    settings.set_value("reserve.quorum.act", False)
    _lead(q)
    e = q.s.reserve_quorum_epoch()
    q.probe("a1", e=e + 1)
    assert q.meta() == ("peer", "follower", e + 1), "прежний act=false: эпоха больше по пробе не принята"


def test_qstate_of_my_line_with_a_larger_epoch_adopts_and_a_smaller_one_does_not(q):
    _lead(q)
    e = q.s.reserve_quorum_epoch()
    q.s.reserve_quorum_pair_in("qstate", {"l": "a", "e": e, "holder": "self", "r": "lead"})
    assert q.meta() == ("self", "holder", e), "qstate с той же эпохой отнял право записи"
    q.s.reserve_quorum_pair_in("qstate", {"l": "b", "e": e + 7, "holder": "self", "r": "lead"})
    assert q.meta() == ("self", "holder", e), "qstate чужой линии принят за мою эпоху"
    q.s.reserve_quorum_pair_in("qstate", {"l": "a", "e": e + 1, "holder": "peer", "r": "lead"})
    assert q.meta() == ("peer", "follower", e + 1), "qstate своей линии с эпохой больше не принят"


# ── гость ───────────────────────────────────────────────────

def test_the_guest_leader_fences_its_own_base_the_same_way(services, monkeypatch):
    """Лидер-гость (клон основы у резерва) — то же правило на своей базе:
    состав ему даёт бот резерва (`quorum{l, g, members}`), голосующие — a, a1, a2."""
    monkeypatch.setattr(config, "GUEST", True)
    q = _Q(services, monkeypatch)
    services.reserve_quorum_guest_in({"l": "a", "g": 1, "members": MEMBERS, "port": 8789})
    q.tick()
    assert q.meta()[:2] == ("self", "follower"), "гость на старте лидера пишет решения"
    q.probe("a1")
    q.probe("a")
    q.tick()
    assert q.meta()[:2] == ("self", "holder"), "гость с большинством «да» не вернулся к записи"
    q.advance(W + 1)
    q.tick()
    q.advance(T_DOWN)
    acts = q.tick()
    assert q.meta()[:2] == ("self", "follower") and len(_notes(acts, q)) == 1, "гость без большинства не лишён кворума"


# ── роль в `home` у линии с кворумом ────────────────────────────────────────

def test_with_the_quorum_a_foreign_webhook_at_home_makes_a_follower_and_moves_me_to_away(q):
    """Решение 31.10.2026 (вариант Б): 409 дома — вебхук у резерва, а его ставит только гость
    после открытия, то есть мои пользователи у него, даже если эпоха до меня не дошла
    (взятие по коду, шлюз без связи с резервом). Роль — следование, автомат — away:
    оттуда работают возвраты по голосам и рычаг."""
    _lead(q)
    q.s.rsv_update("rsv_peer_state", st_stale=True)        # резерв не подтвердил, что моих не несёт
    q.s.reserve_set_poll("away", why="webhook")
    q.s.reserve_epoch_sync()
    assert q.s.db.jrn_following(), "слово Telegram у линии с кворумом не отдало право записи"
    assert q.s._follow_wanted()[1].startswith("Telegram"), q.s._follow_wanted()
    q.s.reserve_out_tick()
    assert q.s.reserve_out() == "away", "вебхук у резерва без слова резерва оставил автомат дома"


def test_with_the_quorum_a_leftover_webhook_at_a_live_idle_reserve_keeps_me_home(q, monkeypatch):
    """Остаток вебхука: живой резерв после моего перехода домой говорит, что моих не несёт —
    не держатель; его снимет зависший вебхук (outbound_stuck), автомат дома."""
    from awgbot.util import timeutil
    _lead(q)
    monkeypatch.setattr(q.s, "reserve_peer_seen", lambda: "ok")
    q.s.rsv_update("rsv_peer_state", session=True, inn="idle", st_stale=False,
                   at=timeutil.to_iso(timeutil.shift(timeutil.now(), 3600)))
    q.s.reserve_set_poll("away", why="webhook")
    q.s.reserve_epoch_sync()
    assert not q.s.db.jrn_following(), "остаток вебхука у живого резерва без гостя отдал право записи"
    assert q.s._follow_wanted()[1] == "вебхук у резерва без гостя", q.s._follow_wanted()
    q.s.reserve_out_tick()
    assert q.s.reserve_out() == "home", "остаток вебхука повёл автомат в away"


def test_without_the_quorum_a_foreign_webhook_at_home_still_makes_a_follower(q):
    """Линия на матрице — правило 4.1.0 без изменений."""
    q.active = False
    q.s.rsv_update("rsv_peer_state", st_stale=True)
    q.s.reserve_set_poll("away", why="webhook")
    q.s.reserve_epoch_sync()
    assert q.s.db.jrn_following(), "без кворума вебхук у резерва больше не отдаёт право записи"


def test_with_the_quorum_a_reserve_serving_my_clients_after_home_makes_a_follower(q):
    _lead(q)
    rm.st_in(q.s, **{"in": "serving"})
    q.s.reserve_epoch_sync()
    assert q.s.db.jrn_following(), "резерв несёт моих пользователей, а основа с кворумом пишет решения"


# ── гость: состояние «жду состав» ───────────────────────────────────────────

def test_the_guest_starts_without_write_until_the_composition_arrives(services, monkeypatch):
    """Решение 31.10.2026 (вариант 2): гость стартует в состоянии `waiting` —
    без права записи, пока бот резерва не пришлёт состав; «кворум выключен» это не снимает.
    Состав пришёл — старт лидера, первое большинство «да» возвращает запись."""
    monkeypatch.setattr(config, "GUEST", True)
    q = _Q(services, monkeypatch)
    assert services.reserve_quorum_guest_phase() == "waiting"
    services.reserve_quorum_guest_start()
    assert q.meta()[:2] == ("self", "follower"), "гость на старте без состава пишет"
    assert services.reserve_quorum_fenced(), "загородка бота не знает, что гость ждёт состав"
    assert (services.rsv_get("rsv_qlog").get("fenced") or {}).get("hold"), "отметка «жду состав» не на диске"
    for _ in range(3):
        q.tick()                                              # машины лидера нет — но это не «кворум выключен»
        q.advance(T_DOWN)
    assert q.meta()[:2] == ("self", "follower"), "такт без состава снял ограждение гостя"
    services.reserve_quorum_guest_in({"l": "a", "g": 1, "members": MEMBERS, "port": 8789})
    assert services.reserve_quorum_guest_phase() == "ready"
    assert not (services.rsv_get("rsv_qlog").get("fenced") or {}).get("hold"), "отметка «жду состав» не снята составом"
    q.tick()
    assert q.meta()[:2] == ("self", "follower"), "старт лидера дал запись до первого большинства"
    q.probe("a1")
    q.probe("a")
    q.tick()
    assert q.meta()[:2] == ("self", "holder"), "гость с большинством «да» не вернулся к записи"


# ── гость: эпоха по решению о переезде ──────────────────────────────────────

def _guest_with_epoch(services, monkeypatch) -> _Q:
    """Гость, которому эпоху передали (открытие по точкам или коду, передача бота)."""
    monkeypatch.setattr(config, "GUEST", True)
    q = _Q(services, monkeypatch)
    services.db.jrn_pass(holder="peer", role="follower", why="подготовка")
    services.db.jrn_pass(holder="self", role="holder", why="подготовка: открытие")
    assert q.meta()[:2] == ("self", "holder") and q.meta()[2] >= 1
    return q


def _restart(services) -> None:
    """Перезапуск процесса гостя: память кворума с нуля, база та же."""
    for k in [k for k in services.__dict__ if k.startswith(("_quo", "_rsv_q", "_guest_q")) and k != "_quorum_info"]:
        services.__dict__.pop(k)


def _armed(q) -> dict:
    return dict(q.s.rsv_get("rsv_qlog").get("armed") or {})


def test_a_guest_opened_by_a_decision_keeps_the_write_while_the_voters_are_silent(services, monkeypatch):
    """Открытие по аварийному коду: голосующие о госте — основа и её шлюзы — молчат по
    определению. Право записи (и с ним вебхук) даёт решение, а не их «да»."""
    q = _guest_with_epoch(services, monkeypatch)
    services.reserve_quorum_guest_start()
    assert q.meta()[:2] == ("self", "holder"), "старт гостя отнял право записи у эпохи по решению"
    assert services.guest_can_take_tg(), "вебхук гостю после открытия не положен"
    assert not services.reserve_quorum_fenced() and not q.fenced_mark()
    services.reserve_quorum_guest_in({"l": "a", "g": 1, "members": MEMBERS, "port": 8789})
    acts = []
    for _ in range(6):
        acts += q.tick()
        q.advance(W)
    assert q.meta()[:2] == ("self", "holder"), "правило лидера оградило гостя до первого большинства"
    assert _notes(acts, q) == [] and not q.fenced_mark(), "без голосов после открытия — Т-К7"
    assert services.reserve_quorum_count()["role"] == "lead" and not _armed(q)


def test_the_first_majority_puts_the_rule_in_force_for_the_guest(services, monkeypatch):
    q = _guest_with_epoch(services, monkeypatch)
    services.reserve_quorum_guest_start()
    services.reserve_quorum_guest_in({"l": "a", "g": 1, "members": MEMBERS, "port": 8789})
    q.tick()
    q.probe("a1")
    q.tick()
    assert not _armed(q), "одно «да» из трёх отмечено большинством"
    q.probe("a1")
    q.probe("a2")
    assert _notes(q.tick(), q) == [], "первое большинство после открытия — не Т-К8: кворума не теряли"
    assert _armed(q).get("e") == q.meta()[2], "первое большинство под эпохой не отмечено"
    acts = _fence(q)
    assert q.meta()[:2] == ("self", "follower") and len(_notes(acts, q)) == 1, "после первого большинства потеря голосов не ограждает"


def test_a_restart_before_the_first_majority_keeps_the_write_and_after_it_does_not(services, monkeypatch):
    q = _guest_with_epoch(services, monkeypatch)
    services.reserve_quorum_guest_start()
    services.reserve_quorum_guest_in({"l": "a", "g": 1, "members": MEMBERS, "port": 8789})
    q.tick()
    _restart(services)
    services.reserve_quorum_guest_start()
    assert q.meta()[:2] == ("self", "holder"), "перезапуск до первого большинства отнял право записи"
    services.reserve_quorum_guest_in({"l": "a", "g": 1, "members": MEMBERS, "port": 8789})
    q.tick()
    q.probe("a")
    q.probe("a1")
    q.tick()
    assert _armed(q)
    _restart(services)
    services.reserve_quorum_guest_start()                     # большинство уже было: основа могла забрать пользователей, пока гостя не было
    assert q.meta()[:2] == ("self", "follower"), "перезапуск после первого большинства оставил право записи"
    services.reserve_quorum_guest_in({"l": "a", "g": 1, "members": MEMBERS, "port": 8789})
    q.tick()
    assert q.meta()[:2] == ("self", "follower")
    q.probe("a")
    q.probe("a1")
    q.tick()
    assert q.meta()[:2] == ("self", "holder"), "первое большинство после перезапуска не вернуло запись"


def test_an_epoch_handed_over_to_a_running_guest_needs_no_votes(services, monkeypatch):
    """Переезд кнопкой: гость стартует следующим, машина лидера уже есть, эпоху ему передают позже."""
    monkeypatch.setattr(config, "GUEST", True)
    q = _Q(services, monkeypatch)
    services.db.jrn_pass(holder="peer", role="follower", why="подготовка: следую за основой")
    services.reserve_quorum_guest_start()
    services.reserve_quorum_guest_in({"l": "a", "g": 1, "members": MEMBERS, "port": 8789})
    q.tick()
    assert q.meta()[:2] == ("peer", "follower")
    services.db.jrn_pass(holder="self", role="holder", why="передача бота")
    for _ in range(4):
        q.tick()
        q.advance(W)
    assert q.meta()[:2] == ("self", "holder"), "эпоха, переданная гостю, ограждена до голосов"
    assert services.reserve_quorum_count()["role"] == "lead"


def test_an_epoch_taken_back_by_the_base_leaves_the_guest_without_the_write(services, monkeypatch):
    q = _guest_with_epoch(services, monkeypatch)
    services.reserve_quorum_guest_start()
    services.reserve_quorum_guest_in({"l": "a", "g": 1, "members": MEMBERS, "port": 8789})
    q.tick()
    e = q.meta()[2]
    q.probe("a", e=e + 1)                                     # основа забрала пользователей: проба с эпохой больше
    q.tick()
    assert q.meta() == ("peer", "follower", e + 1), "эпоха основы больше не принята гостем без первого большинства"
    assert services.reserve_quorum_count()["role"] == "fenced"


# ── вторая сторона без новой формы канала ───────────────────────────────────

def test_a_leader_fenced_before_the_peer_turned_out_to_lack_the_new_form_gets_its_writes_back(q):
    """Лидер лишился кворума, а вторая сторона оказалась сервером прежнего выпуска (возможности названы,
    новой формы канала среди них нет): голосования с ней нет вовсе, машины лидера такт не ведёт — снять
    ограждение больше некому. Второй писатель при этом невозможен: принять пользователей такая сторона
    не может. Без снятия бот этого сервера не принимал бы решения, пока не обновят второй сервер."""
    from awgbot.common import pairid1
    _lead(q)
    _fence(q)
    assert q.s.reserve_quorum_fenced(), "подготовка: лидер не лишён кворума"
    prior = list(pairid1.CAPS_PRIOR) + list(pairid1.JOURNAL_CAPS_PRIOR)
    q.s.rsv_update("rsv_peer_state", caps=prior)
    assert q.s.reserve_peer_below_floor(), "подготовка: вторая сторона не считается стороной без новой формы"
    assert q.s.quorum_tick() == []                      # общий такт кворума: он решает, вести ли машину лидера
    assert not q.s.reserve_quorum_fenced(), "ограждение осталось — решения этого сервера стоят до обновления второго"
    assert q.meta()[:2] == ("self", "holder")
    assert q.fenced_mark().get("on") is False
