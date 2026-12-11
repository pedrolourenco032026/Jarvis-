"""Tests for the Life OS store, tool and CLI."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from click.testing import CliRunner

from openjarvis.life.store import LifeError, LifeStore, next_occurrence, parse_due

TODAY = date(2026, 12, 11)  # a Friday


@pytest.fixture
def store(tmp_path: Path) -> LifeStore:
    s = LifeStore(tmp_path / "life.db", today_fn=lambda: TODAY)
    yield s
    s.close()


# ── dates ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("today", "2026-12-11"),
        ("tomorrow", "2026-12-12"),
        ("+3d", "2026-12-14"),
        ("2w", "2026-12-25"),
        ("1m", "2027-01-11"),
        ("1y", "2027-12-11"),
        ("monday", "2026-12-14"),
        ("fri", "2026-12-18"),  # today excluded
        ("next week", "2026-12-14"),
        ("eom", "2026-12-31"),
        ("eow", "2026-12-13"),
        ("2027-03-01", "2027-03-01"),
        ("none", None),
    ],
)
def test_parse_due(text: str, expected: str | None) -> None:
    assert parse_due(text, TODAY) == expected


def test_parse_due_rejects_garbage() -> None:
    with pytest.raises(LifeError):
        parse_due("whenever", TODAY)


def test_month_end_clamps() -> None:
    assert next_occurrence("monthly", date(2027, 1, 31)) == date(2027, 2, 28)
    assert next_occurrence("weekdays", date(2026, 12, 11)) == date(2026, 12, 14)
    assert next_occurrence("every 2 week", TODAY) == date(2026, 12, 25)


# ── tasks ──────────────────────────────────────────────────────────────────


def test_task_views(store: LifeStore) -> None:
    store.add_task("overdue", due="2026-12-01")
    store.add_task("today", due="today")
    store.add_task("soon", due="+3d")
    store.add_task("later", due="+30d")
    store.add_task("inbox item")
    titles = lambda view: [t["title"] for t in store.list_tasks(view)]  # noqa: E731
    assert titles("overdue") == ["overdue"]
    assert titles("today") == ["overdue", "today"]
    assert titles("upcoming") == ["today", "soon"]
    assert titles("inbox") == ["inbox item"]
    assert len(titles("open")) == 5


def test_priority_words_and_validation(store: LifeStore) -> None:
    assert store.add_task("a", priority="high")["priority"] == 2
    assert store.add_task("b", priority="P1")["priority"] == 1
    with pytest.raises(LifeError):
        store.add_task("c", priority=9)
    with pytest.raises(LifeError):
        store.add_task("   ")


def test_recurring_completion_schedules_next(store: LifeStore) -> None:
    t = store.add_task("Pay rent", due="2026-12-01", recurrence="monthly")
    res = store.complete_task(t["id"])
    assert res["task"]["status"] == "done"
    # Overdue recurring task skips past occurrences instead of piling up.
    assert res["next"]["due"] == "2027-01-01"
    assert res["next"]["recurrence"] == "monthly"
    with pytest.raises(LifeError):
        store.complete_task(t["id"])


def test_recurrence_without_due_starts_today(store: LifeStore) -> None:
    t = store.add_task("Stretch", recurrence="daily")
    assert t["due"] == "2026-12-11"
    assert store.complete_task(t["id"])["next"]["due"] == "2026-12-12"


def test_update_task_clears_and_relinks(store: LifeStore) -> None:
    g = store.add_goal("Goal", area="career")
    t = store.add_task("x", due="today", goal_id=g["id"])
    assert t["area"] == "career"  # inherited from goal
    t = store.update_task(t["id"], due="none", goal_id="none", priority=1)
    assert t["due"] is None and t["goal_id"] is None and t["priority"] == 1


def test_unknown_ids_raise(store: LifeStore) -> None:
    with pytest.raises(LifeError):
        store.complete_task(99)
    with pytest.raises(LifeError):
        store.add_task("x", goal_id=42)


# ── goals ──────────────────────────────────────────────────────────────────


def test_goals_and_stalled_detection(store: LifeStore) -> None:
    g1 = store.add_goal("Half marathon", area="health", target_date="2027-05-01")
    g2 = store.add_goal("Emergency fund", area="finance")
    store.add_task("Buy shoes", goal_id=g1["id"])
    d = store.dashboard()
    assert [g["id"] for g in d["stalled_goals"]] == [g2["id"]]
    goals = {g["id"]: g for g in store.list_goals()}
    assert goals[g1["id"]]["open_tasks"] == 1
    done = store.update_goal(g2["id"], status="done")
    assert done["progress"] == 100
    assert [g["id"] for g in store.list_goals("active")] == [g1["id"]]
    with pytest.raises(LifeError):
        store.update_goal(g1["id"], status="bogus")


# ── habits ─────────────────────────────────────────────────────────────────


def test_daily_habit_streak(store: LifeStore) -> None:
    store.add_habit("Read")
    for day in ("2026-12-08", "2026-12-09", "2026-12-10"):
        store.log_habit("read", day=day)
    h = store.habit_status()[0]
    # Not logged today yet: streak still counts from yesterday.
    assert h["streak"] == 3 and not h["done_today"]
    h = store.log_habit("Read")
    assert h["streak"] == 4 and h["done_today"] and h["last_7"] == 4


def test_weekly_habit(store: LifeStore) -> None:
    store.add_habit("Gym", cadence="weekly", target=2)
    # Last week (Mon 30 Nov... ) target met; this week one session so far.
    store.log_habit("Gym", day="2026-12-01")
    store.log_habit("Gym", day="2026-12-03")
    h = store.log_habit("Gym", day="2026-12-09")
    assert h["this_week"] == 1
    assert h["streak"] == 1
    with pytest.raises(LifeError):
        store.add_habit("Gym ", cadence="weekly")  # duplicate after strip
    with pytest.raises(LifeError):
        store.log_habit("nope")


# ── reviews ────────────────────────────────────────────────────────────────


def test_reviews(store: LifeStore) -> None:
    store.add_review("weekly", "Good week")
    store.add_review("daily", "Shipped it")
    assert [r["content"] for r in store.list_reviews("weekly")] == ["Good week"]
    assert len(store.list_reviews()) == 2
    with pytest.raises(LifeError):
        store.add_review("yearly", "x")


# ── tool ───────────────────────────────────────────────────────────────────


def test_tool_round_trip(tmp_path: Path) -> None:
    from openjarvis.tools.life_manage import LifeManageTool

    tool = LifeManageTool(db_path=tmp_path / "life.db")
    r = tool.execute(action="add_goal", title="Learn Spanish", area="learning")
    assert r.success and "Learn Spanish" in r.content
    gid = r.metadata["data"]["id"]
    r = tool.execute(action="add_task", title="Book a tutor", goal_id=gid, due="+2d")
    assert r.success
    tid = r.metadata["data"]["id"]
    r = tool.execute(action="dashboard")
    assert "Book a tutor" in r.content and "Learn Spanish" in r.content
    r = tool.execute(action="complete_task", id=tid)
    assert r.success and "Done" in r.content
    r = tool.execute(action="list_tasks", view="done", format="json")
    assert '"Book a tutor"' in r.content


def test_tool_errors_are_reported_not_raised(tmp_path: Path) -> None:
    from openjarvis.tools.life_manage import LifeManageTool

    tool = LifeManageTool(db_path=tmp_path / "life.db")
    assert not tool.execute(action="complete_task").success
    assert not tool.execute(action="add_task", title="x", due="someday?").success
    assert not tool.execute(action="explode").success
    assert tool.spec.name == "life_manage"


# ── CLI ────────────────────────────────────────────────────────────────────


@pytest.fixture
def cli_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    monkeypatch.setenv("OPENJARVIS_HOME", str(home))
    return home


def test_cli_capture_and_dashboard(cli_home: Path) -> None:
    from openjarvis.cli import cli

    runner = CliRunner()
    r = runner.invoke(cli, ["life", "goal", "add", "Run", "a", "10k", "-a", "health"])
    assert r.exit_code == 0, r.output
    r = runner.invoke(cli, ["life", "add", "Buy", "shoes", "-g", "1", "-d", "today"])
    assert r.exit_code == 0, r.output
    r = runner.invoke(cli, ["life", "add", "Pay", "rent", "-r", "monthly"])
    assert r.exit_code == 0, r.output
    r = runner.invoke(cli, ["life", "done", "2"])
    assert r.exit_code == 0 and "next:" in r.output
    r = runner.invoke(cli, ["life"])
    assert r.exit_code == 0
    assert "Buy shoes" in r.output and "Run a 10k" in r.output
    r = runner.invoke(cli, ["life", "add", "x", "-d", "whenever"])
    assert r.exit_code != 0 and "Could not understand date" in r.output


def test_cli_setup_installs_persona(cli_home: Path) -> None:
    from openjarvis.cli import cli

    r = CliRunner().invoke(cli, ["life", "setup"])
    assert r.exit_code == 0, r.output
    persona = cli_home / "personas" / "life-os"
    assert "chief of staff" in (persona / "SOUL.md").read_text()
    assert (persona / "USER.md").exists()
    (persona / "USER.md").write_text("custom")
    CliRunner().invoke(cli, ["life", "setup"])
    assert (persona / "USER.md").read_text() == "custom"  # not overwritten


def test_cli_plan_delegates_to_agent(
    cli_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib

    import click

    from openjarvis.cli import cli

    ask_mod = importlib.import_module("openjarvis.cli.ask")

    calls: list[dict] = []

    @click.command()
    @click.argument("query", nargs=-1)
    @click.option("--agent", "agent_name")
    @click.option("--tools", "tool_names")
    @click.option("--persona", "persona_name")
    def fake_ask(query, agent_name, tool_names, persona_name):
        calls.append(
            dict(query=query, agent=agent_name, tools=tool_names, persona=persona_name)
        )

    monkeypatch.setattr(ask_mod, "ask", fake_ask)
    runner = CliRunner()
    runner.invoke(cli, ["life", "setup"])
    r = runner.invoke(cli, ["life", "plan", "I", "have", "a", "flight", "at", "6pm"])
    assert r.exit_code == 0, r.output
    (call,) = calls
    assert call["agent"] == "orchestrator"
    assert call["persona"] == "life-os"
    assert "life_manage" in call["tools"]
    assert "daily plan" in call["query"][0] and "flight at 6pm" in call["query"][0]


def test_preset_resolves() -> None:
    from openjarvis.cli._presets import resolve_preset

    path = resolve_preset("life-os")
    assert path is not None
    text = path.read_text()
    assert "life_manage" in text and 'persona_name = "life-os"' in text
