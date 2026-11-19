"""Живость второго сервера (такт `reserve.liveness`): по приёму на линке пары, проба словом `ping` по подозрению;
«нет связи» — `evt_reservePair_peer_down` один раз и закрытие сессии; признак жизни — `evt_reservePair_peer_up` один
раз; непрочитанный счётчик — «не узнать», не тишина."""
from __future__ import annotations

from awgbot.agent.wire.pair import words

from ._make import PEER, make, wait


def _ticks(rig, n: int, *, grow: bool = False) -> None:
    for _ in range(n):
        rig.live_tick(5, grow=grow)


def _downs(rig) -> list:
    return rig.events.of("evt_reservePair_peer_down")


def _ups(rig) -> list:
    return rig.events.of("evt_reservePair_peer_up")


def test_silence_and_unanswered_probes_are_down_once_and_close_the_session(inviter):
    """Цена ошибки: администратор не узнаёт, что второй сервер пропал, либо получает «нет связи» на каждом такте; а
    сессия к мёртвой стороне держит слова, которые никуда не уходят."""
    inviter.run()
    peer, side, _ = inviter.open()
    _ticks(inviter, 14)                                   # 70 с тишины: подозрение на 40-й, «нет связи» на 55-й
    downs = _downs(inviter)
    assert len(downs) == 1, f"«нет связи» сказано {len(downs)} раз"
    assert downs[0].fields["peer"] == PEER and downs[0].fields["since"], "поля события не по каталогу"
    assert peer.wait_closed() and peer.closed_by_session, "сессия к недоступной стороне не закрыта"
    assert inviter.session.alive() is False
    view = inviter.view()
    assert view.down_since is not None
    _ticks(inviter, 10)
    assert len(_downs(inviter)) == 1, "«нет связи» повторилось"


def test_39_seconds_of_silence_send_no_probe(inviter):
    """Цена ошибки: проба на каждый пропущенный keepalive — лишние слова и ложные подозрения."""
    inviter.run()
    peer, side, _ = inviter.open()
    _ticks(inviter, 8)                                    # 40 с — первый такт задаёт начало отсчёта
    assert [g.kind for g in inviter.drain(peer, side)] == []
    assert _downs(inviter) == []


def test_the_probe_is_a_ping_and_a_pong_with_its_nonce_is_life(inviter):
    """Цена ошибки: живой сервер с редким keepalive признан мёртвым — сессия рвётся, переезд готовится зря."""
    inviter.run()
    peer, side, _ = inviter.open()
    pings = 0
    for _ in range(30):
        inviter.live_tick(5)
        for g in inviter.drain(peer, side, quiet=0.05):
            if g.kind == "ping":
                pings += 1
                peer.send(side.word(words.Pong(n=g.word.n)))
                assert peer.wait_idle()
    assert pings >= 1, "по подозрению проба не ушла"
    assert _downs(inviter) == [], "ответ на пробу своим нонсом не признан жизнью"


def test_a_replayed_pong_is_not_life(inviter):
    """Цена ошибки: старый `pong` из записи держит мёртвую сторону «на связи». Повтор записанного слова не проходит
    привязку к сессии (номер `seq`): сессия рвётся, а признаком жизни он не становится."""
    inviter.run()
    peer, side, _ = inviter.open()
    for _ in range(14):
        inviter.live_tick(5)
        for g in inviter.drain(peer, side, quiet=0.05):
            if g.kind == "ping":
                peer.send(side.word(words.Pong(n=g.word.n), seq=side.seq))
                assert peer.wait_closed()
    assert len(_downs(inviter)) == 1


def test_any_signed_word_of_the_session_is_life_even_a_pong_to_another_probe(inviter):
    """Цена ошибки: живая вторая сторона, ответившая на прежнюю пробу (её `pong` разминулся с новой), объявлена
    недоступной, хотя её слово прошло подпись и привязку к сессии — любое такое слово признак жизни."""
    inviter.run()
    peer, side, _ = inviter.open()
    for _ in range(30):
        inviter.live_tick(5)
        for g in inviter.drain(peer, side, quiet=0.05):
            if g.kind == "ping":
                peer.send(side.word(words.Pong(n="0" * 16)))
                assert peer.wait_idle()
    assert _downs(inviter) == []


def test_any_word_of_the_peer_is_life(inviter):
    """Цена ошибки: сторона, говорящая словами журнала, но с редким keepalive, объявлена недоступной."""
    inviter.run()
    peer, side, _ = inviter.open()
    for i in range(30):
        inviter.live_tick(5)
        if i % 6 == 0:
            peer.send(side.word(words.Blocks(addrs=())))
            assert peer.wait_idle()
    assert _downs(inviter) == []


def test_a_growing_receive_counter_is_life_without_probes(inviter):
    """Цена ошибки: час простоя здоровой пары даёт пробы и ложные «нет связи»."""
    inviter.run()
    peer, side, _ = inviter.open()
    _ticks(inviter, 40, grow=True)
    assert [g.kind for g in inviter.drain(peer, side) if g.kind == "ping"] == []
    assert _downs(inviter) == []


def test_life_after_down_is_up_once(inviter):
    """Цена ошибки: администратор не узнаёт, что второй сервер вернулся, либо получает «снова на связи» каждые 5 с."""
    inviter.run()
    inviter.open()
    _ticks(inviter, 14)
    assert len(_downs(inviter)) == 1
    _ticks(inviter, 4, grow=True)
    ups = _ups(inviter)
    assert len(ups) == 1, f"«снова на связи» сказано {len(ups)} раз"
    assert ups[0].fields["peer"] == PEER
    assert inviter.view().down_since is None


def test_an_unread_counter_is_not_silence(inviter):
    """Цена ошибки: отказ службы хоста на чтении счётчика объявляет второй сервер недоступным («не узнать» ≠ «нет»)."""
    inviter.run()
    _ticks(inviter, 1, grow=True)
    inviter.rx = None
    _ticks(inviter, 40)
    assert _downs(inviter) == [], "непрочитанный счётчик сочтён тишиной"


def test_without_a_session_a_silent_link_is_still_down(inviter):
    """Цена ошибки: при упавшей сессии (сокет не поднимается) пропажа второго сервера не видна вовсе."""
    _ticks(inviter, 14)
    assert len(_downs(inviter)) == 1


def test_without_a_pair_there_is_no_liveness(tmp_path):
    """Цена ошибки: сервер без пары шлёт администратору «второй сервер недоступен»."""
    rig = make(tmp_path)
    try:
        rig.unpaired()
        rig.rx = 0
        _ticks(rig, 30)
        assert _downs(rig) == [] and _ups(rig) == []
    finally:
        rig.halt()


def test_the_suspect_and_probe_terms_are_the_settings(tmp_path):
    """Цена ошибки: администратор поднял `reserve.suspect_seconds` под медленный линк, а «нет связи» приходит по
    прежнему сроку."""
    rig = make(tmp_path, settings={"reserve.suspect_seconds": 60, "reserve.probe_seconds": 20})
    try:
        _ticks(rig, 16)                                   # 80 с: подозрение на 65-й, срок пробы ещё не вышел
        assert _downs(rig) == [], "«нет связи» раньше срока из настроек"
        _ticks(rig, 2)
        assert wait(lambda: len(_downs(rig)) == 1), "«нет связи» не пришло по сроку из настроек"
    finally:
        rig.halt()


def test_liveness_tick_reads_the_pair_link_counter(inviter):
    """Цена ошибки: живость судят не по линку пары (другой интерфейс) — второй сервер «жив» по чужому трафику."""
    _ticks(inviter, 1)
    calls = inviter.peers.calls_of("link_live")
    assert calls and all(c["iface"] == "awgp0" for c in calls)


def test_a_suspect_term_below_the_floor_is_not_honoured(tmp_path):
    """Цена ошибки: `reserve.suspect_seconds` ниже keepalive линка (25–35 с) — живой второй сервер между двумя
    keepalive объявляется недоступным."""
    rig = make(tmp_path, settings={"reserve.suspect_seconds": 10, "reserve.probe_seconds": 15})
    try:
        _ticks(rig, 10)                                   # 50 с: по настройке «нет связи» было бы на 25-й
        assert _downs(rig) == [], "порог подозрения ниже планки keepalive + такт исполнен"
        _ticks(rig, 2)
        assert len(_downs(rig)) == 1, "по планке (40 + 15 с) «нет связи» не пришло"
    finally:
        rig.halt()
