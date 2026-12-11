"""``jarvis life`` — Life OS: goals, tasks, habits, reviews and the agent.

Quick capture and lookups run instantly against ``~/.openjarvis/life.db``
without loading a model. ``plan``, ``checkin``, ``review`` and ``talk`` hand
off to the agent (``jarvis ask`` with the life-os persona and tools).
"""

from __future__ import annotations

import shutil
from pathlib import Path

import click

from openjarvis.life.store import (
    LifeError,
    LifeStore,
    format_dashboard,
    format_goal,
    format_habit,
    format_task,
)

PERSONA_NAME = "life-os"
LIFE_TOOLS = (
    "life_manage,think,calculator,web_search,user_profile_manage,"
    "memory_manage,digest_collect"
)

ROUTINE_PROMPTS = {
    "plan": (
        "Run my daily plan routine now. Start with life_manage dashboard. "
        "If email/calendar connectors are available, use digest_collect for "
        "gmail, gcalendar and google_tasks over the last 24 hours and capture "
        "any new commitments as tasks. Then give me: top 3 for today with "
        "time estimates, decisions on anything overdue, calendar constraints, "
        "and one habit nudge. Save a short daily review note."
    ),
    "checkin": (
        "Run my evening check-in routine. Show today's planned and due tasks "
        "from life_manage, then ask me what got done in one question. "
        "If I already told you, complete those tasks, reschedule the rest to "
        "realistic dates, log habits and save a daily review."
    ),
    "review": (
        "Run my weekly review routine with life_manage: summarise what got "
        "done in the last 7 days, update each active goal's progress, clear "
        "the inbox (schedule, link to a goal, or drop), give every stalled "
        "goal a next action, scan the next 14 days for admin deadlines, and "
        "propose the 3 outcomes for next week. Save a weekly review."
    ),
}


def _out(text: str) -> None:
    click.echo(text)


def _store() -> LifeStore:
    return LifeStore()


def _fail(exc: Exception) -> None:
    raise click.ClickException(str(exc))


def _persona_dir() -> Path:
    from openjarvis.core.paths import get_config_dir

    return get_config_dir() / "personas" / PERSONA_NAME


@click.group(invoke_without_command=True)
@click.pass_context
def life(ctx: click.Context) -> None:
    """Life OS: goals, tasks, habits, reviews. No subcommand shows the dashboard."""
    if ctx.invoked_subcommand is None:
        ctx.invoke(dashboard)


@life.command("dashboard")
@click.option("--days", default=7, show_default=True, help="Look-ahead window.")
def dashboard(days: int) -> None:
    """Overdue, today, upcoming, inbox, goals and habits."""
    with _store() as s:
        _out(format_dashboard(s.dashboard(days=days), s.today()))


# ── tasks ────────────────────────────────────────────────────────────────


@life.command("add")
@click.argument("title", nargs=-1, required=True)
@click.option(
    "--due", "-d", default=None, help="today, tomorrow, +3d, fri, 2027-01-31…"
)
@click.option(
    "--area", "-a", default=None, help="health, career, finance, admin, home…"
)
@click.option("--priority", "-p", default=None, help="1-4 (1 = critical).")
@click.option("--goal", "-g", "goal_id", type=int, default=None, help="Parent goal id.")
@click.option(
    "--every",
    "-r",
    "recurrence",
    default=None,
    help="daily, weekdays, weekly, monthly, yearly, 'every 2 weeks'.",
)
@click.option("--notes", "-n", default="", help="Free-text notes.")
@click.option(
    "--estimate",
    "-e",
    "estimate_min",
    type=int,
    default=None,
    help="Estimated minutes.",
)
def add_task(title, due, area, priority, goal_id, recurrence, notes, estimate_min):
    """Capture a task: jarvis life add Renew passport -d +2w -a admin -p 2"""
    with _store() as s:
        try:
            t = s.add_task(
                " ".join(title),
                area=area,
                due=due,
                priority=priority,
                goal_id=goal_id,
                recurrence=recurrence,
                notes=notes,
                estimate_min=estimate_min,
            )
        except LifeError as exc:
            _fail(exc)
        _out("Added " + format_task(t, s.today()))


@life.command("done")
@click.argument("task_ids", nargs=-1, type=int, required=True)
def done(task_ids):
    """Complete one or more tasks by id."""
    with _store() as s:
        for tid in task_ids:
            try:
                res = s.complete_task(tid)
            except LifeError as exc:
                _fail(exc)
            msg = f"Done: #{tid} {res['task']['title']}"
            if res["next"]:
                msg += f"  → next: {res['next']['due']} (#{res['next']['id']})"
            _out(msg)


@life.command("drop")
@click.argument("task_ids", nargs=-1, type=int, required=True)
def drop(task_ids):
    """Drop tasks you decided not to do."""
    with _store() as s:
        for tid in task_ids:
            try:
                t = s.drop_task(tid)
            except LifeError as exc:
                _fail(exc)
            _out(f"Dropped: #{tid} {t['title']}")


@life.command("edit")
@click.argument("task_id", type=int)
@click.option("--title", default=None)
@click.option("--due", "-d", default=None, help="New due date ('none' clears).")
@click.option("--area", "-a", default=None)
@click.option("--priority", "-p", default=None)
@click.option("--goal", "-g", "goal_id", default=None, help="Goal id ('none' unlinks).")
@click.option(
    "--every", "-r", "recurrence", default=None, help="'none' stops repeating."
)
@click.option("--notes", "-n", default=None)
def edit(task_id, title, due, area, priority, goal_id, recurrence, notes):
    """Change a task (reschedule, re-prioritise, link to a goal…)."""
    with _store() as s:
        try:
            t = s.update_task(
                task_id,
                title=title,
                due=due,
                area=area,
                priority=priority,
                goal_id=goal_id,
                recurrence=recurrence,
                notes=notes,
            )
        except LifeError as exc:
            _fail(exc)
        _out("Updated " + format_task(t, s.today()))


@life.command("tasks")
@click.option(
    "--view",
    "-v",
    default="open",
    show_default=True,
    type=click.Choice(["open", "today", "overdue", "upcoming", "inbox", "done", "all"]),
)
@click.option("--area", "-a", default=None)
@click.option("--goal", "-g", "goal_id", type=int, default=None)
@click.option("--days", default=7, show_default=True)
def tasks(view, area, goal_id, days):
    """List tasks."""
    with _store() as s:
        try:
            rows = s.list_tasks(view=view, area=area, goal_id=goal_id, days=days)
        except LifeError as exc:
            _fail(exc)
        out = "\n".join(format_task(t, s.today()) for t in rows) or "(no tasks)"
        _out(out)


# ── goals ────────────────────────────────────────────────────────────────


@life.group("goal")
def goal() -> None:
    """Manage goals."""


@goal.command("add")
@click.argument("title", nargs=-1, required=True)
@click.option("--area", "-a", default=None)
@click.option("--why", "-w", default="", help="Why it matters (used for motivation).")
@click.option("--metric", "-m", default="", help="How you'll measure it.")
@click.option("--by", "target_date", default=None, help="Target date.")
def goal_add(title, area, why, metric, target_date):
    """Add a goal: jarvis life goal add Run a half marathon -a health --by 2027-05-01"""
    with _store() as s:
        try:
            g = s.add_goal(
                " ".join(title),
                area=area,
                why=why,
                metric=metric,
                target_date=target_date,
            )
        except LifeError as exc:
            _fail(exc)
        _out("Added goal " + format_goal(g))
        _out(f"Next: jarvis life add <first action> --goal {g['id']}")


@goal.command("list")
@click.option(
    "--status",
    default="active",
    show_default=True,
    type=click.Choice(["active", "paused", "done", "dropped", "all"]),
)
def goal_list(status):
    """List goals with task counts."""
    with _store() as s:
        rows = s.list_goals(status)
        out = "\n".join(format_goal(g) for g in rows) or "(no goals)"
        _out(out)


@goal.command("update")
@click.argument("goal_id", type=int)
@click.option("--progress", type=int, default=None, help="0-100.")
@click.option(
    "--status", default=None, type=click.Choice(["active", "paused", "done", "dropped"])
)
@click.option("--title", default=None)
@click.option("--why", default=None)
@click.option("--metric", default=None)
@click.option("--by", "target_date", default=None)
def goal_update(goal_id, progress, status, title, why, metric, target_date):
    """Update progress, status or details of a goal."""
    with _store() as s:
        try:
            g = s.update_goal(
                goal_id,
                progress=progress,
                status=status,
                title=title,
                why=why,
                metric=metric,
                target_date=target_date,
            )
        except LifeError as exc:
            _fail(exc)
        _out("Updated goal " + format_goal(g))


# ── habits ───────────────────────────────────────────────────────────────


@life.group("habit")
def habit() -> None:
    """Track habits and streaks."""


@habit.command("add")
@click.argument("name", nargs=-1, required=True)
@click.option("--weekly", "cadence", flag_value="weekly", default=False)
@click.option("--daily", "cadence", flag_value="daily", default=True)
@click.option(
    "--target",
    type=int,
    default=1,
    show_default=True,
    help="Times per period (for weekly habits).",
)
@click.option("--goal", "-g", "goal_id", type=int, default=None)
def habit_add(name, cadence, target, goal_id):
    """Add a habit: jarvis life habit add Gym --weekly --target 3"""
    with _store() as s:
        try:
            h = s.add_habit(
                " ".join(name),
                cadence=cadence or "daily",
                target=target,
                goal_id=goal_id,
            )
        except LifeError as exc:
            _fail(exc)
        _out(f"Added habit #{h['id']} {h['name']} ({h['cadence']})")


@habit.command("log")
@click.argument("habit_ref", nargs=-1, required=True)
@click.option("--day", default=None, help="Defaults to today.")
def habit_log(habit_ref, day):
    """Log a habit by name or id."""
    with _store() as s:
        try:
            h = s.log_habit(" ".join(habit_ref), day=day)
        except LifeError as exc:
            _fail(exc)
        _out("Logged " + format_habit(h))


@habit.command("list")
def habit_list():
    """Show habits and streaks."""
    with _store() as s:
        out = "\n".join(format_habit(h) for h in s.habit_status()) or "(no habits)"
        _out(out)


# ── reviews ──────────────────────────────────────────────────────────────


@life.command("note")
@click.argument("content", nargs=-1, required=True)
@click.option(
    "--kind",
    "-k",
    default="note",
    show_default=True,
    type=click.Choice(["daily", "weekly", "monthly", "quarterly", "note"]),
)
def note(content, kind):
    """Save a journal / review note."""
    with _store() as s:
        try:
            r = s.add_review(kind, " ".join(content))
        except LifeError as exc:
            _fail(exc)
        _out(f"Saved {r['kind']} note for {r['day']}")


# ── setup & agent routines ───────────────────────────────────────────────


@life.command("setup")
@click.option("--force", is_flag=True, help="Overwrite existing persona files.")
def setup(force: bool) -> None:
    """Install the life-os persona (SOUL/USER/MEMORY.md) and initialise the database."""
    src = Path(__file__).resolve().parents[1] / "life" / "persona"
    dest = _persona_dir()
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("SOUL.md", "USER.md", "MEMORY.md"):
        target = dest / name
        if target.exists() and not force:
            _out(f"kept     {target}")
            continue
        shutil.copyfile(src / name, target)
        _out(f"wrote    {target}")
    with _store() as s:
        _out(f"database {s.db_path}")
    _out(
        "\nNext:\n"
        "  1. jarvis init --preset life-os --force   (Claude-powered config)\n"
        "  2. export ANTHROPIC_API_KEY=...   (or edit the preset for a local model)\n"
        f"  3. edit {dest / 'USER.md'}  (or just tell Jarvis about yourself)\n"
        '  4. jarvis life talk "Here are my goals for 2027: ..."\n'
        "  5. jarvis life plan   every morning; jarvis life review   every Sunday"
    )


def _run_agent(ctx: click.Context, prompt: str) -> None:
    from openjarvis.cli.ask import ask

    persona = PERSONA_NAME if (_persona_dir() / "SOUL.md").exists() else None
    if persona is None:
        _out(
            "life-os persona not installed; run `jarvis life setup` "
            "for the full chief-of-staff behaviour."
        )
    ctx.invoke(
        ask,
        query=(prompt,),
        agent_name="orchestrator",
        tool_names=LIFE_TOOLS,
        persona_name=persona,
    )


@life.command("talk")
@click.argument("message", nargs=-1, required=True)
@click.pass_context
def talk(ctx: click.Context, message) -> None:
    """Talk to your chief of staff: jarvis life talk "pay rent on the 1st" """
    _run_agent(ctx, " ".join(message))


def _routine(name: str):
    @click.pass_context
    @click.argument("extra", nargs=-1)
    def _cmd(ctx: click.Context, extra) -> None:
        prompt = ROUTINE_PROMPTS[name]
        if extra:
            prompt += "\n\nExtra context from me: " + " ".join(extra)
        _run_agent(ctx, prompt)

    _cmd.__doc__ = {
        "plan": "Morning: today's plan from tasks, goals, email and calendar.",
        "checkin": "Evening: agent closes out the day and reschedules leftovers.",
        "review": "Weekly review: progress, inbox, stalled goals, next week's top 3.",
    }[name]
    return _cmd


for _name in ROUTINE_PROMPTS:
    life.command(_name)(_routine(_name))
