"""Самопроверка стенда модуля: модуль поднят своей сборкой поверх подставного.

Стенд стоит на ядре (временная база схемой ядра, `Kernel.after_commit` для выпуска событий),
поэтому эти тесты исполнимы, когда у ядра есть тело.

Цена ошибки: стенд, который зовёт `build` с аргументами не по его подписи, принимает `Built` под
чужим именем, исполняет шаги старта не в порядке групп или не связывает коммит соседа с тактом,
даёт зелёные тесты модулям, которые не соберутся в роли.
"""
from __future__ import annotations

import types
from dataclasses import dataclass
from typing import Protocol

import pytest

from awgbot.agent.kernel.sched import Job, OnDemand
from awgbot.agent.kernel.wiring import AssemblyError, Built, ModuleDef, Start
from awgbot.proto.ops import read
from tests5.kit import bound, fake, stand, unbound


class Api(Protocol):
    @read
    def boot(self) -> bool:
        """Сказать о загрузке; ответ — удержано ли."""


class Names(Protocol):
    def name(self) -> str: ...


class Hold(Protocol):
    def held(self, what: str) -> bool: ...


@dataclass(frozen=True)
class _Limits:
    kind: str


@dataclass(frozen=True)
class Decl:
    key: str
    default: object
    limits: _Limits = _Limits("int")
    file: str = "agent/health.yaml"
    hot: bool = True
    secret: bool = False


STEP = Decl("app.health.step", 60)


def definition() -> ModuleDef:
    model = types.ModuleType("toy_model")
    model.SETTINGS = (STEP,)                                       # type: ignore[attr-defined]
    api = types.ModuleType("toy_api")
    api.Api = Api                                                  # type: ignore[attr-defined]
    return ModuleDef(name="health", model=model, api=api)


def build(base, *, names: Names, hold):
    trace: list[str] = []

    class Ops:
        def boot(self) -> bool:
            base.events.emit("evt_health_host_rebooted", "server", {"host": names.name()})
            return hold.get().held(str(base.conf.get(STEP)))

    def sweep():
        trace.append(f"sweep:{base.actor()}")
        return None

    return Built(name="health", contract=Api, api=Ops(),
                 jobs=(Job("health.sweep", OnDemand(), sweep, wake=("identity",)),),     # identity ниже health
                 starts=(Start("health.hello", lambda: trace.append("hello"), after_listen=True),
                         Start("health.load", lambda: trace.append("load")))), trace


def up(tmp_path, **kw):
    names = fake(Names)
    names.answer("name", "srv")
    hold = fake(Hold)
    hold.answer("held", True)
    deps = {"names": names, "hold": bound(hold)}
    deps.update(kw)

    def made(base, **args):
        built, trace = build(base, **args)
        made.trace = trace                                         # type: ignore[attr-defined]
        return built

    st = stand(made, "health", tmp_path, definition=definition(), settings={"app.health.step": 30}, **deps)
    return st, made.trace, hold                                    # type: ignore[attr-defined]


def test_an_operation_reaches_neighbours_ports_settings_and_events(tmp_path):
    st, _, hold = up(tmp_path)
    assert st.api.boot() is True
    assert hold.calls_of("held") == [{"what": "30"}], "настройка теста не дошла до модуля"
    assert st.events.kinds() == [("evt_health_host_rebooted", "server")], "выпуск вне транзакции не засчитан"


def test_start_steps_go_before_listen_then_after(tmp_path):
    st, trace, _ = up(tmp_path)
    assert st.start() == ("health.load", "health.hello"), "шаги старта не в порядке групп"
    assert trace == ["load", "hello"]


def test_a_commit_of_the_neighbour_below_wakes_the_job_and_the_tick_runs_it(tmp_path):
    st, trace, _ = up(tmp_path)
    st.commit_of("settings")
    assert st.sched.woken() == ()
    st.commit_of("identity")
    assert st.sched.run_woken() == ("health.sweep",)
    assert trace == ["sweep:None"], "такт исполнен не от себя"


def test_the_actor_of_a_call_is_the_tests_word(tmp_path):
    st, trace, _ = up(tmp_path)
    st.act_as("telegram:100200300")
    st.tick("health.sweep")
    assert trace == ["sweep:telegram:100200300"]


def test_arguments_not_by_the_build_signature_are_refused(tmp_path):
    def strict_build(base, *, names):
        raise AssertionError("build позван с аргументами не по подписи")

    with pytest.raises(AssertionError, match="не по подписи build"):
        stand(strict_build, "health", tmp_path, definition=definition(), nams=fake(Names))


def test_a_port_place_without_an_implementation_refuses_when_taken(tmp_path):
    st, _, _ = up(tmp_path, hold=unbound("health.hold"))
    with pytest.raises(AssemblyError):
        st.api.boot()


def test_a_built_under_another_name_is_refused(tmp_path):
    def other(base, **_):
        return Built(name="healthy", contract=Api, api=object())

    with pytest.raises(AssertionError, match="под именем"):
        stand(other, "health", tmp_path, definition=definition())


def test_a_setting_the_module_did_not_declare_is_refused(tmp_path):
    with pytest.raises(AssertionError, match="не объявлена"):
        stand(lambda base: None, "health", tmp_path, definition=definition(), settings={"app.health.stp": 1})


def test_a_neighbour_named_like_an_argument_of_the_stand_goes_by_the_neighbours_dict(tmp_path):
    """Сосед, чьё имя аргумента сборки занято самим стендом (`settings`), передаётся словарём `neighbours`; имя,
    названное и там, и аргументом, — ошибка теста."""
    seen: dict[str, object] = {}

    def made(base, *, settings, names):
        seen.update(settings=settings, names=names, step=base.conf.get(STEP))
        return Built(name="health", contract=Api, api=object())

    neighbour = object()
    stand(made, "health", tmp_path, definition=definition(), settings={"app.health.step": 30},
          neighbours={"settings": neighbour}, names="n")
    assert seen == {"settings": neighbour, "names": "n", "step": 30}
    with pytest.raises(AssertionError, match="дважды"):
        stand(made, "health", tmp_path / "again", definition=definition(), neighbours={"names": 1}, names=2)
