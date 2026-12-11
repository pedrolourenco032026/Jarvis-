"""``jarvis life`` — Life OS: goals, tasks, habits, reviews and the agent.

Quick capture and lookups run instantly against ``~/.openjarvis/life.db``
without loading a model. ``plan``, ``checkin``, ``review`` and ``talk`` hand
off to the agent (``jarvis ask`` with the life-os persona and tools).
"""

from __future__ import annotations

import shutil
import sys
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
        "  5. jarvis life plan   every morning; jarvis life review   every Sunday\n"
        "  6. jarvis life briefing setup   (daily briefing on Telegram)"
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


# ── Telegram morning briefing ────────────────────────────────────────────

# Env vars a cron-run briefing may need; saved to a 0600 env file on setup.
_CRON_ENV_KEYS = [
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "OPENROUTER_API_KEY",
    "OLLAMA_HOST",
    "TAVILY_API_KEY",
]


@life.group("briefing")
def briefing() -> None:
    """Daily morning briefing delivered to Telegram."""


@briefing.command("setup")
@click.option("--token", default=None, help="Bot token from @BotFather.")
@click.option("--chat-id", default=None, help="Skip auto-detection.")
@click.option(
    "--time",
    "at",
    default="07:30",
    show_default=True,
    help="Local time to send, HH:MM.",
)
@click.option(
    "--no-agent", is_flag=True, help="Send the database brief only (no model call)."
)
@click.option("--no-schedule", is_flag=True, help="Don't install the cron job.")
def briefing_setup(token, chat_id, at, no_agent, no_schedule) -> None:
    """Connect a Telegram bot, send a test message and schedule the briefing."""
    import os
    import platform

    from openjarvis.life import briefing as b

    try:
        hour, minute = b.parse_time(at)
    except ValueError as exc:
        _fail(exc)
    settings = b.BriefingSettings.load()
    if not token:
        token = settings.telegram_token or os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        _out(
            "1. In Telegram, message @BotFather, send /newbot, pick a name.\n"
            "2. Paste the token it gives you below."
        )
        token = click.prompt("Bot token", hide_input=True).strip()
    try:
        bot = b.get_bot(token)
    except b.TelegramError as exc:
        _fail(exc)
    username = bot.get("username", "")
    _out(f"Bot OK: @{username}")

    if not chat_id:
        chats = b.discover_chats(token)
        if not chats:
            _out(
                f"Open https://t.me/{username} in Telegram and press Start "
                "(or send any message)."
            )
            click.prompt("Then press Enter", default="", show_default=False)
            chats = b.discover_chats(token)
        if not chats:
            _fail(
                b.TelegramError(
                    "No messages found for the bot yet. Message it, then re-run "
                    "`jarvis life briefing setup`, or pass --chat-id."
                )
            )
        private = [c for c in chats if c["type"] == "private"] or chats
        chat_id = private[0]["id"]
        _out(f"Chat found: {private[0]['name'] or chat_id} ({chat_id})")

    settings.telegram_token = token
    settings.chat_id = str(chat_id)
    settings.time = f"{hour:02d}:{minute:02d}"
    settings.use_agent = not no_agent
    settings.bot_username = username
    path = settings.save()
    _out(f"Saved {path} (private, mode 600)")

    try:
        b.send_telegram(
            token,
            settings.chat_id,
            f"Jarvis connected. Your briefing arrives daily at {settings.time}.",
        )
    except b.TelegramError as exc:
        _fail(exc)
    _out("Test message sent — check Telegram.")

    if no_schedule:
        _out("Not scheduled. Send manually: jarvis life briefing send")
        return
    if platform.system() == "Windows":
        exe = sys.executable
        _out(
            "Windows: create the schedule with:\n"
            f"  schtasks /Create /SC DAILY /ST {settings.time} /TN JarvisBriefing "
            f'/TR "\\"{exe}\\" -m openjarvis.cli life briefing send"'
        )
        return
    saved = b.write_env_file(_CRON_ENV_KEYS)
    if saved:
        _out(
            f"Saved {', '.join(saved)} for the scheduled run in {b.env_path()} "
            "(mode 600)"
        )
    elif settings.use_agent:
        _out(
            "Note: no model API key in your environment; the scheduled run "
            "will use the basic brief unless a local engine is running."
        )
    try:
        b.install_cron(hour, minute)
    except (OSError, RuntimeError) as exc:
        _fail(
            click.ClickException(
                f"Could not install cron job ({exc}). Add this line with "
                f"`crontab -e`:\n{b.cron_line(hour, minute)}"
            )
        )
    _out(
        f"Scheduled daily at {settings.time} (cron, this machine's local time).\n"
        f"Log: {b.log_path()}\n"
        "Try it now: jarvis life briefing send"
    )


@briefing.command("send")
@click.option("--dry-run", is_flag=True, help="Print instead of sending.")
@click.option("--no-agent", is_flag=True, help="Skip the model; database brief only.")
def briefing_send(dry_run: bool, no_agent: bool) -> None:
    """Build today's briefing and send it to Telegram now."""
    from datetime import datetime

    from openjarvis.life import briefing as b

    settings = b.BriefingSettings.load()
    with _store() as s:
        text, source = b.build_briefing(
            s, use_agent=settings.use_agent and not no_agent
        )
    stamp = datetime.now().isoformat(timespec="seconds")
    if dry_run:
        _out(text)
        _out(f"\n[{stamp}] dry run ({source}), not sent")
        return
    try:
        n = b.send_telegram(settings.telegram_token, settings.chat_id, text)
    except b.TelegramError as exc:
        _fail(exc)
    _out(f"[{stamp}] briefing sent ({source}, {n} message{'s' if n > 1 else ''})")


@briefing.command("status")
def briefing_status() -> None:
    """Show briefing configuration and schedule."""
    from openjarvis.life import briefing as b

    s = b.BriefingSettings.load()
    _out(f"Bot:      {'@' + s.bot_username if s.bot_username else '(not set)'}")
    _out(f"Token:    {'set' if s.telegram_token else 'missing'}")
    _out(f"Chat id:  {s.chat_id or 'missing'}")
    _out(f"Time:     {s.time}")
    _out(f"Mode:     {'agent' if s.use_agent else 'basic (no model)'}")
    try:
        line = b.cron_installed()
    except OSError:
        line = None
    _out(f"Schedule: {'installed' if line else 'not installed'}")
    _out(f"Log:      {b.log_path()}")


@briefing.command("disable")
def briefing_disable() -> None:
    """Remove the scheduled briefing (settings are kept)."""
    from openjarvis.life import briefing as b

    try:
        removed = b.remove_cron()
    except (OSError, RuntimeError) as exc:
        _fail(exc)
    _out("Schedule removed." if removed else "No schedule was installed.")
