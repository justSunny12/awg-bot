"""Вход слияния копии вне процесса агента (`python -m awgbot agent restore`): копия под ключом файла плана,
сверка плана с планом вопроса, результат рядом с живой базой, живая база только читается, выход — архив с
итогом последним и файлы агента под `.restore-new`, отказ — строка с кодом и ни одного файла результата.

Цена ошибки: вход, открывший живую базу на запись, портит её до того, как сценарий решит, менять ли; план,
не сверенный с вопросом, исполняет не то, что человек видел; результат, оставшийся после отказа, сценарий
поставил бы на место; итог не той формы — шаг старта молчит об устройствах, которые не встали; событие,
выпущенное слиянием, — сообщение людям о восстановлении, которого они не просили.
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Any

import pytest

from awgbot.agent import restore as entry
from awgbot.agent.backups import _crypto, merging as bk
from awgbot.agent.backups._archive import DB_NAME, UI_NAME
from awgbot.agent.backups._label import NAME as LABEL, SCHEMA
from awgbot.agent.backups._restore import PLAN, PLAN_KEY
from awgbot.agent.backups.build import COPIES
from awgbot.agent.backups.starts import merge_of
from awgbot.agent.kernel.merging import Merging
from awgbot.agent.kernel.wholedb import open_ro
from awgbot.agent.kernel.wiring import Built
from awgbot.agent.main import DB_FILE
from awgbot.proto import release
from tests5.service.backups._entry import CREATED, Rig, members, refusal, rig, steps, tar

assert rig                                          # фикстура обвязки — в пространстве имён модуля


@pytest.mark.parametrize("same", [True, False])
def test_the_entry_leaves_a_result_beside_the_live_base_and_the_live_base_untouched(rig, same):
    raw = rig.prepare(same=same)
    before, at = rig.live.read_bytes(), os.stat(rig.live).st_mtime_ns
    rc, out, err = rig.run(raw)
    assert rc == 0, err
    assert (rig.live.read_bytes(), os.stat(rig.live).st_mtime_ns) == (before, at), "живая база тронута"
    assert rig.news() == [f"data/{DB_FILE}{bk.SUFFIX}"]
    assert not [p for p in rig.data.iterdir() if p.name.startswith(DB_FILE + bk.SUFFIX + "-")], "спутники результата"
    with open_ro(rig.data / (DB_FILE + bk.SUFFIX)) as got:
        # на той же линии основа — живая, отметка загрузки — её; на другой основа — копия, а ключ current — живой
        assert got.state("host_boot_id") == "live-boot"
        with open_ro(rig.tmp / ("same.db" if same else "other.db")) as copy:
            assert got.state("db_line") == copy.state("db_line")
    merge = merge_of(json.loads(members(out)[bk.MERGE]))
    assert merge is not None and merge.line == ("same" if same else "clean")


def test_the_outcome_carries_the_plan_the_lost_with_profile_numbers_and_the_closed(rig, monkeypatch):
    from awgbot.agent.kernel.merging import Lost

    def lost(m: Merging) -> None:
        m.lost.append(Lost(device="phone", profile="Anna", profile_id=7, address="192.0.2.5/32"))
    steps(monkeypatch, Built("probe", object, None, merge={"main": lost}))
    rc, out, err = rig.run(rig.prepare(same=False))
    assert rc == 0, err
    doc = json.loads(members(out)[bk.MERGE])
    assert doc["lost"] == [{"device": "phone", "profile": "Anna", "profile_id": 7, "address": "192.0.2.5/32"}]
    assert (doc["blocked"], doc["expired"], doc["created_at"]) == ([], 0, CREATED)
    got = merge_of(doc)
    assert got is not None and [d.device for d in got.lost] == ["phone"]


def test_agent_files_go_beside_the_live_ones_and_host_files_into_the_archive(rig, monkeypatch):
    def put(m: Merging) -> None:
        m.put("agent/schedule.yaml", b"agent-file")
        m.put("awg/awg0.conf", b"host-file")
    steps(monkeypatch, Built("probe", object, None, merge={"main": put}))
    raw = rig.prepare(same=False, extra={UI_NAME: b"ui-bytes", bk.DISPLAY: b"display", "bot/bot.env": b"BOT_TOKEN=DUMMY"})
    rc, out, err = rig.run(raw)
    assert rc == 0, err
    assert (rig.etc / ("agent/schedule.yaml" + bk.SUFFIX)).read_bytes() == b"agent-file"
    assert (rig.data / (bk.UI + bk.SUFFIX)).read_bytes() == b"ui-bytes"
    got = members(out)
    assert set(got) == {"awg/awg0.conf", bk.DISPLAY, bk.MERGE}, "токен бота или файлы агента ушли в архив службы хоста"
    assert got["awg/awg0.conf"] == b"host-file" and got[bk.DISPLAY] == b"display"


def test_on_the_same_line_the_traces_of_the_interface_stay_live_and_the_display_comes_from_the_copy(rig):
    rc, out, err = rig.run(rig.prepare(extra={UI_NAME: b"ui-bytes", bk.DISPLAY: b"display"}))
    assert rc == 0, err
    assert not (rig.data / (bk.UI + bk.SUFFIX)).exists(), "на той же линии следы интерфейса пришли из копии"
    assert members(out)[bk.DISPLAY] == b"display"


def test_the_assembly_writes_nothing_in_the_live_folders(rig):
    raw = rig.prepare(same=False)
    before = rig.tree()
    rc, _out, err = rig.run(raw)
    assert rc == 0, err
    assert rig.tree() == before


def test_the_merge_adds_no_events_to_the_queue_of_the_result(rig, monkeypatch):
    def step(m: Merging) -> None:
        pass
    steps(monkeypatch, Built("probe", object, None, merge={"main": step}))
    with open_ro(rig.tmp / "other.db") as base:
        had = base.one(("ev_outbox",), "SELECT COUNT(*) FROM ev_outbox")
    rc, _out, err = rig.run(rig.prepare(same=False))
    assert rc == 0, err
    with open_ro(rig.data / (DB_FILE + bk.SUFFIX)) as got:
        assert got.one(("ev_outbox",), "SELECT COUNT(*) FROM ev_outbox")[0] == had[0]  # type: ignore[index]


def test_the_role_is_built_without_the_host_service(rig, monkeypatch):
    seen: list[Any] = []
    real = entry.server_role.server

    def server(base: Any, host: Any, site: Any) -> Any:
        seen.append(host)
        return real(base, host, site)
    monkeypatch.setattr(entry.server_role, "server", server)
    rc, _out, err = rig.run(rig.prepare())
    assert rc == 0, err
    from awgbot.agent.kernel.host import HostRefused
    with pytest.raises(HostRefused) as e:
        seen[0].of("update", object).busy()
    assert e.value.refusal.code == "unavailable"


def test_a_changed_plan_refuses_merge_and_leaves_nothing(rig):
    raw = rig.prepare(tweak=lambda doc: doc.update(line="foreign"))
    rc, out, err = rig.run(raw)
    assert (rc, out, refusal(err)["code"]) == (1, b"", "merge")
    assert rig.news() == []


@pytest.mark.parametrize("spoil, code", [
    (lambda doc: doc.update({PLAN_KEY: base64.b64encode(b"\x01" * 32).decode()}), "decrypt"),
    (lambda doc: doc.pop(PLAN_KEY), "decrypt"),
])
def test_a_copy_not_under_the_key_of_the_plan_is_refused(rig, spoil, code):
    rc, _out, err = rig.run(rig.prepare(tweak=spoil))
    assert (rc, refusal(err)["code"]) == (1, code)
    assert rig.news() == []


@pytest.mark.parametrize("plan", [b"", b"[]", b"{" + b" " * bk.PLAN_MAX + b"}"])
def test_a_plan_not_an_object_or_over_the_limit_refuses_plan(rig, plan):
    raw = rig.prepare()
    rig.plan = plan
    rc, _out, err = rig.run(raw)
    assert (rc, refusal(err)["code"]) == (1, "plan")


def test_the_entry_reads_nothing_from_the_folder_of_copies(rig):
    """План — только с дескриптора: подлинник в каталоге копий служба хоста уже убрала, а чужой файл на его
    месте вход не читает."""
    raw = rig.prepare()
    (rig.data / COPIES / PLAN).write_bytes(b"not a plan")
    rc, _out, err = rig.run(raw)
    assert rc == 0, err


def test_a_copy_without_a_label_or_a_base_is_refused(rig):
    sealed = _crypto.seal(tar({"agent/x.yaml": b"x"}), rig.key)
    rig.prepare()
    rc, _out, err = rig.run(sealed)
    assert (rc, refusal(err)["code"]) == (1, "not_backup")
    rc, _out, err = rig.run(_crypto.seal(b"not a tar", rig.key))
    assert (rc, refusal(err)["code"]) == (1, "unpack")


def test_a_copy_of_a_newer_release_is_refused(rig, monkeypatch):
    raw = rig.prepare()
    monkeypatch.setattr(release, "VERSION", "5.0.0")
    label = {"schema": SCHEMA, "version": "5.9.0", "db_line": "x", "created_at": CREATED, "gateways": []}
    newer = _crypto.seal(tar({LABEL: json.dumps(label).encode(), DB_NAME: (rig.tmp / "same.db").read_bytes()}),
                         rig.key)
    assert raw
    rc, _out, err = rig.run(newer)
    assert (rc, refusal(err)["code"]) == (1, "newer")


def test_a_step_failing_in_the_middle_leaves_no_result(rig, monkeypatch):
    def broken(m: Merging) -> None:
        raise RuntimeError("step")
    steps(monkeypatch, Built("probe", object, None, merge={"main": lambda m: m.put("agent/schedule.yaml", b"x")}),
           Built("broken", object, None, merge={"main": broken}))
    stale = rig.etc / ("agent/old.yaml" + bk.SUFFIX)
    stale.write_bytes(b"old")
    nested = rig.etc / "agent" / "sub" / ("deep.yaml" + bk.SUFFIX)
    nested.parent.mkdir()
    nested.write_bytes(b"old")
    rc, out, err = rig.run(rig.prepare(same=False))
    assert (rc, out, refusal(err)["code"]) == (1, b"", "merge")
    assert rig.news() == [], "после отказа остались файлы результата"


def test_a_broken_live_settings_file_is_a_refusal_not_a_crash(rig, caplog):
    """Причина названа и сказана человеку словами сценария: трассировки в его терминале и журнале нет."""
    (rig.etc / "agent/resource_alerts.yaml").write_text("a: 1\n\tb: 2\n", encoding="utf-8")
    rc, out, err = rig.run(rig.prepare(extra={"agent/resource_alerts.yaml": b"DUMMY: 1\n"}))
    assert (rc, out) == (1, b"")
    assert refusal(err) == {"code": "merge", "detail": "settings agent/resource_alerts.yaml"}
    assert [r for r in caplog.records if r.exc_info] == [] and "Traceback" not in err
    assert rig.news() == []


# ── пересчёт подписок и учёта ───────────────────────────────────────────────

GB = 1 << 30
SOON, EXPIRED = "evt_subscription_expires_soon", "evt_subscription_expired"
LIVE_STEPS = [[4320, "DUMMY-3d"]]                  # действующие пороги: трое суток
COPY_STEPS = [[60, "DUMMY-1h"]]                    # пороги в файлах копии — другие


def _steps_file(root: Path, steps: list[list[Any]]) -> Path:
    """Файл настроек подписок с порогами — записью владельца ключа, в раскладке частей."""
    from awgbot.agent.kernel.conf import Files, place
    from awgbot.agent.subscription.model import THRESHOLDS
    (root / place(THRESHOLDS)[0]).parent.mkdir(parents=True, exist_ok=True)
    files = Files(root)
    files.declare([THRESHOLDS])
    files.put(THRESHOLDS, steps)                   # type: ignore[arg-type]
    return root / place(THRESHOLDS)[0]


class People:
    """Профили со сроками и счётчиками в базе — операциями договоров роли сервера над ней."""

    def __init__(self, rig: Rig, monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
        from awgbot.agent.kernel.db import Kernel
        from tests5.kit.host import FakeHost
        from tests5.net.peers._make import MAIN, Box, Scene
        self.rig, self.actor = rig, [None]
        monkeypatch.setattr(entry, "call_actor", lambda: self.actor[0])
        self.kernel = Kernel(path)
        # устройства заводятся при службе хоста на месте: интерфейс сервера — подставной, из набора сети
        self.host = FakeHost()
        Scene(self.host, Box(MAIN, ("10.8.0.1/24",)))
        with monkeypatch.context() as m:
            m.setattr(entry.HostClient, "absent", lambda: self.host)
            self.role = entry.assemble(rig.conf, self.kernel, rig.clock.clock)
        # такты после слияния — как у агента после старта: по действующим настройкам, принятым его сверкой
        next(s for s in self.role.of("settings").starts if s.name == "settings.load").run()

    def api(self, name: str) -> Any:
        return self.role.of(name).api

    def tick(self, name: str) -> None:
        """Такт модуля роли руками, как его исполнит планировщик агента."""
        job = next(j for j in self.role.of(name.split(".", 1)[0]).jobs if j.name == name)
        job.run()

    def as_(self, who: str | None) -> None:
        self.actor[0] = who                        # type: ignore[call-overload]

    def profile(self, tg: int, name: str, kind: str | None) -> int:
        created = self.api("users").create(name, 0)
        code = self.api("users").invite(created.id).code
        self.as_(f"telegram:{tg}")
        self.api("identity").claim(code, "", "")
        self.as_(None)
        pid = int(created.id)
        if kind is not None:
            with self.kernel.tx(immediate=True):
                self.api("subscription").start(pid, kind)
        return pid

    def device(self, tg: int, profile: int, name: str) -> tuple[int, str]:
        self.as_(f"telegram:{tg}")
        made = self.api("devices").add(profile, name)
        self.as_(None)
        return int(made.id), str(made.address).split("/")[0]

    def limited(self, tg: int, device: int, used: int) -> None:
        """Предел устройства и расход месяца сверх него (счётчики — записью владельца учёта)."""
        from awgbot.agent.traffic.store import Store
        self.as_(f"telegram:{tg}")
        self.api("traffic").limit_device_put(device, GB)
        self.as_(None)
        store = Store(self.kernel)
        with store.tx(immediate=True):
            store.add([(device, used, 0)])

    def month_mark(self, month: str) -> None:
        """Отметка месяца последнего сброса счётчиков — записью владельца учёта: месяц раньше нынешнего такт
        сброса сам не запишет (часы назад не идут)."""
        from awgbot.agent.traffic.store import Store
        store = Store(self.kernel)
        with store.tx(immediate=True):
            store.state_put("last_monthly_reset", month)

    def close(self) -> None:
        self.kernel.close()


def _seed(rig: Rig, monkeypatch: pytest.MonkeyPatch, *, month: str) -> dict[str, Any]:
    """Живая база: A — неделя, истекает до слияния; B — неделя, к слиянию до конца двое суток (порог
    действующих настроек пересечён, порогов копии — нет); C — без срока и без расхода; D — предел устройства
    превышен; `month` — месяц последнего сброса счётчиков."""
    _steps_file(rig.etc, LIVE_STEPS)
    w = People(rig, monkeypatch, rig.live)
    w.month_mark(month)
    a = w.profile(700, "Ann", "week")
    rig.clock.shift(days=3)
    b = w.profile(701, "Bob", "week")
    c, d = w.profile(702, "Cid", None), w.profile(703, "Dan", None)
    got = {"a": a, "b": b, "c": c, "d": d}
    for key, tg, pid in (("da", 700, a), ("db", 701, b), ("dc", 702, c), ("dd", 703, d)):
        got[key] = w.device(tg, pid, "Phone")
    w.limited(703, got["dd"][0], 2 * GB)
    w.close()
    rig.clock.shift(days=5)
    return got


def _kinds(path: Path, after: int = 0) -> list[str]:
    with open_ro(path) as db:
        rows = db.rows(("ev_outbox",), "SELECT kind FROM ev_outbox WHERE seq > ? ORDER BY seq", (after,))
    return [str(r[0]) for r in rows]


def _top(path: Path) -> int:
    with open_ro(path) as db:
        got = db.one(("ev_outbox",), "SELECT COALESCE(MAX(seq), 0) FROM ev_outbox")
    return int(got[0])                             # type: ignore[index]


def _merged(rig: Rig, copy_steps: list[list[Any]] | None = None) -> dict[str, Any]:
    extra: dict[str, bytes] = {}
    if copy_steps is not None:
        extra["agent/subscription.yaml"] = _steps_file(rig.tmp / "copy-etc", copy_steps).read_bytes()
    rc, out, err = rig.run(rig.prepare(extra=extra))
    assert rc == 0, err
    return json.loads(members(out)[bk.MERGE])


def test_a_control_without_the_merge_would_speak_of_the_ended_and_the_soon(rig, monkeypatch):
    """Без пересчёта слияния тот же такт сроков сказал бы об истёкшем и о скором — тесты ниже не пусты."""
    from awgbot.agent.kernel.wholedb import copy_file as copy
    _seed(rig, monkeypatch, month="2026-01")
    copy(rig.live, rig.tmp / "control.db")
    w = People(rig, monkeypatch, rig.tmp / "control.db")
    top = _top(rig.tmp / "control.db")
    w.tick("subscription.expiry")
    w.close()
    kinds = _kinds(rig.tmp / "control.db", top)
    assert EXPIRED in kinds and SOON in kinds


def test_the_merge_closes_the_ended_silently_and_marks_the_crossed_step_of_the_live_settings(rig, monkeypatch):
    """Порог помечен по действующим настройкам: по порогам копии (час) или умолчаниям трое суток не были бы
    помечены, и такт с действующими порогами сказал бы о них."""
    seeded = _seed(rig, monkeypatch, month="2026-01")
    top = _top(rig.live)
    _merged(rig, copy_steps=COPY_STEPS)
    result = rig.data / (DB_FILE + bk.SUFFIX)
    assert _kinds(result, top) == [], "пересчёт слияния выпустил события"
    w = People(rig, monkeypatch, result)
    blocks = w.api("blocks")
    assert list(blocks.profile(seeded["a"]).reasons) == ["expiry"]
    assert [list(blocks.profile(seeded[k]).reasons) for k in "bc"] == [[], []]
    after = _top(result)
    w.tick("subscription.expiry")
    assert list(blocks.profile(seeded["a"]).reasons) == ["expiry"]
    assert [list(blocks.profile(seeded[k]).reasons) for k in "bc"] == [[], []], "такт после слияния закрыл живых"
    w.close()
    assert _kinds(result, after) == [], "порог действующих настроек не помечен сказанным: такт повторил бы слово"


@pytest.mark.parametrize("month, over", [("2026-01", True), ("2025-12", False)])
def test_the_traffic_limit_closes_only_by_the_counters_of_this_month(rig, monkeypatch, month, over):
    seeded = _seed(rig, monkeypatch, month=month)
    doc = _merged(rig)
    w = People(rig, monkeypatch, rig.data / (DB_FILE + bk.SUFFIX))
    reasons = list(w.api("blocks").device(seeded["dd"][0]).reasons)
    closed = [str(x) for x in w.api("blocks").closed()]
    w.close()
    assert reasons == (["traffic_device"] if over else [])
    want = sorted([seeded["da"][1], *([seeded["dd"][1]] if over else [])],
                  key=lambda s: tuple(int(p) for p in s.split(".")))
    assert closed == want, "закрытые адреса — не ровно истёкший профиль и превышенный предел"
    assert doc["blocked"] == want


def test_settings_not_accepted_in_the_live_folder_add_no_event_to_the_result(rig):
    """Сверку настроек вход делает ради порогов пересчёта; о непринятом скажет агент на старте."""
    (rig.etc / "agent/subscription.yaml").write_text("notify_thresholds_minutes: DUMMY\nperiod_choices: [never]\n")
    top = _top(rig.live)
    rc, _out, err = rig.run(rig.prepare())
    assert rc == 0, err
    assert _kinds(rig.data / (DB_FILE + bk.SUFFIX), top) == []
