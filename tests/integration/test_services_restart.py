"""Integration: детект рестарта сервиса, переналожение блокировок, гистерезис
алертов загрузки, чистка истории.
"""
import pytest

from awgbot.common import settings
from awgbot.agent.blocks import DeviceBlock
from awgbot.proto import events as ev
from tests import eventkit

pytestmark = pytest.mark.integration


# ── detect_and_handle_restart + reconcile_blocks ─────────────────────────────
def test_first_start_records_but_no_reconcile(services, fake_awg, monkeypatch):
    # первый запуск: stored=None → фиксируем started_at, рестартом не считаем
    assert services.detect_and_handle_restart() is False
    assert services.db.get_state("service_started_at") == fake_awg.started_at


def test_restart_detected_reapplies_blocks(services, fake_awg, make_active_client, monkeypatch):
    client = make_active_client(tg_id=903)
    dc = services.add_device(client.id, "d")
    services._device_set_block(dc.device_id, DeviceBlock.EXPIRY)
    dev = services.db.get_device(dc.device_id)
    services.detect_and_handle_restart()                    # зафиксировать текущий started_at
    # хост перезагрузился → новая метка старта, эфемерные DROP'ы слетели
    fake_awg.blocked.discard(dev.address)
    fake_awg.started_at = "2026-02-02T00:00:00+03:00"
    assert services.detect_and_handle_restart() is True
    assert dev.address in fake_awg.blocked                  # DROP переналожен


def test_reconcile_blocks_skips_unblocked_devices(services, fake_awg, make_active_client):
    client = make_active_client(tg_id=904)
    dc = services.add_device(client.id, "d")                # block_reason == 0
    fake_awg.blocked.clear()
    services.reconcile_blocks()
    dev = services.db.get_device(dc.device_id)
    assert dev.address not in fake_awg.blocked              # незаблокированных не трогаем


def test_reconcile_blocks_collapses_duplicate_drops(services, fake_awg, make_active_client, monkeypatch):
    """Два DROP на заблокированный адрес (гонка прежних выпусков): сверка сводит
    к одному и без prune — иначе снятие блокировки убирало бы одно правило из
    двух, и адрес оставался заблокированным. Чужие дубли не трогаем."""
    from awgbot.infra import awg
    client = make_active_client(tg_id=905)
    dc = services.add_device(client.id, "d")
    services._device_set_block(dc.device_id, DeviceBlock.EXPIRY)
    dev = services.db.get_device(dc.device_id)
    counts = {dev.address: 2, "10.200.0.7": 2}
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(awg, "blocked_ip_counts", lambda: dict(counts), raising=False)
    monkeypatch.setattr(awg, "blocked_ips", lambda: set(counts), raising=False)
    monkeypatch.setattr(awg, "unblock_ip", lambda ip: calls.append(("D", ip)) or counts.pop(ip, None))
    monkeypatch.setattr(awg, "block_ip", lambda ip: calls.append(("I", ip)) or counts.__setitem__(ip, 1))
    assert services.reconcile_blocks() == 1
    assert calls == [("D", dev.address), ("I", dev.address)]
    assert counts == {dev.address: 1, "10.200.0.7": 2}, "чужой дубль тронут или наш не сведён"


# ── check_resource_alerts (гистерезис по стрикам) ────────────────────────────
def test_resource_alert_fires_after_streak_and_recovers(services, fake_awg):
    streak = settings.get_int("app.monitoring.alert_streak", 5)
    hi = {"cpu": 95, "ram": 10, "disk": 10}
    fired = []
    for _ in range(streak):
        assert services.check_resource_alerts(dict(hi)) == []
        fired.append(eventkit.said_names(services))
    # алерт ровно на достижении стрика, ни раньше, ни дважды
    assert all(n == [] for n in fired[:-1])
    assert fired[-1] == [ev.name(ev.evt_health_resource_high, "cpu")]
    (first,) = eventkit.queued(services)
    # не доставлено (Telegram лежит) — следующий тик скажет то же самое: свежая тревога вместо ждущей
    services.check_resource_alerts(dict(hi))
    (again,) = eventkit.queued(services)
    assert again.seq != first.seq and (again.kind, again.variant, again.fields) == (first.kind, first.variant,
                                                                                    first.fields)
    eventkit.ack(services, again)                        # доставлено — взведён
    # держится выше — повторно не спамит
    services.check_resource_alerts(dict(hi))
    assert eventkit.queued(services) == []
    # вернулось в норму на streak замеров подряд → один «отбой»
    lo = {"cpu": 10, "ram": 10, "disk": 10}
    rec = []
    for _ in range(streak):
        services.check_resource_alerts(dict(lo))
        rec.append(eventkit.said_names(services))
    assert all(n == [] for n in rec[:-1])
    assert rec[-1] == [ev.name(ev.evt_health_resource_recovered, "cpu")]
    eventkit.ack(services, eventkit.queued(services)[0])
    assert services.db.get_state("res_alert_cpu") == "0"


def test_resource_alert_none_metric_does_not_move_counters(services, fake_awg):
    streak = settings.get_int("app.monitoring.alert_streak", 5)
    # None по CPU не должен ни копить превышение, ни давать ложный отбой
    for _ in range(streak + 2):
        assert services.check_resource_alerts({"cpu": None, "ram": 10, "disk": 10}) == []
    assert services.db.get_state("res_alert_cpu") in (None, "0") and eventkit.queued(services) == []


# ── purge_old_history ────────────────────────────────────────────────────────
def test_purge_old_history_returns_counts(services, fake_awg):
    # на пустой БД удалять нечего — но SQL по всем _histories должен отработать
    removed = services.purge_old_history()
    assert isinstance(removed, dict)
    assert all(isinstance(v, int) for v in removed.values())


def test_refresh_status_now_writes_state(services, monkeypatch):
    """Кнопка «Обновить»: живой снимок статуса+метрик пишется в state,
    чтобы последующий server_status_cached отдал свежее без exec."""
    from awgbot.infra import awg
    monkeypatch.setattr(awg, "awg_responding", lambda: True)
    monkeypatch.setattr(awg, "service_started_at", lambda: "2026-01-01T00:00:00Z")
    services.db.set_state("last_server_ok", "0")          # было «лежит»
    services.refresh_status_now()
    assert services.db.get_state("server_ok_view") == "1"  # показ обновился на «жив»
    assert services.db.get_state("last_server_ok") == "0", (
        "ключ монитора перезаписан кнопкой — скачок 🔴/🟢 он больше не увидит")
    assert services.server_status_cached()["ok"] is True
    from awgbot.infra import hostmetrics
    snap = hostmetrics.get_host_metrics(services.db)
    assert snap is not None and "cpu" in snap             # метрики записаны
