"""Morning briefing: build a short plan for the day and deliver it on Telegram.

The pipeline is deliberately self-contained so it runs unattended from cron:

1. ``build_briefing`` asks the chief-of-staff agent (life-os persona + tools)
   for today's brief. If the model is unreachable it falls back to a compact
   brief rendered straight from the Life OS database, so a message always
   arrives.
2. ``send_telegram`` posts it through the Bot API (plain text, chunked).
3. ``install_cron`` adds one idempotent line to the user's crontab.

Settings live in ``~/.openjarvis/life_briefing.json`` (mode 0600). Secrets the
cron job needs (bot token, model API key) are kept in that file and in
``~/.openjarvis/briefing.env`` (mode 0600), never in the crontab itself.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from openjarvis.life.store import LifeStore

TELEGRAM_API = "https://api.telegram.org"
TELEGRAM_MAX_LEN = 4096
CRON_MARKER = "# jarvis-life-briefing"

# Tools for the unattended run. No channel_send: delivery is done here, so the
# model only has to write the message.
BRIEFING_TOOLS = [
    "life_manage",
    "digest_collect",
    "user_profile_manage",
    "memory_manage",
    "think",
    "calculator",
]

BRIEFING_PROMPT = """Write my morning briefing for Telegram. It is {weekday} {today}.

Steps:
1. life_manage action=dashboard.
2. If connectors are available, digest_collect sources
   ["gmail", "gcalendar", "google_tasks"] hours_back=24. Capture each real new
   commitment (bill, deadline, appointment, request) as a life_manage task with
   a due date; do not duplicate existing tasks. Skip failing sources silently.
3. Give every stalled goal one concrete next-action task (under 60 min).
4. Save the briefing with life_manage action=add_review kind=daily.

Then reply with ONLY the message text: no preamble, max ~20 lines, plain text
(no markdown tables, no # headers):
- one-line greeting with the date
- TOP 3 today: task id, title, time estimate (max three P1/P2 items)
- OVERDUE: each with a suggested decision (do / move to <date> / drop)
- CALENDAR: today's fixed commitments, if known
- COMING UP: admin deadlines in the next 14 days
- HABIT: one nudge
- one closing line tying today to a goal's "why"
Use task ids like #12 so I can act on them."""


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def _config_dir() -> Path:
    from openjarvis.core.paths import get_config_dir

    return get_config_dir()


def settings_path() -> Path:
    return _config_dir() / "life_briefing.json"


def env_path() -> Path:
    return _config_dir() / "briefing.env"


def log_path() -> Path:
    return _config_dir() / "logs" / "briefing.log"


@dataclass
class BriefingSettings:
    telegram_token: str = ""
    chat_id: str = ""
    time: str = "07:30"
    use_agent: bool = True
    bot_username: str = ""

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "BriefingSettings":
        p = path or settings_path()
        data: Dict[str, Any] = {}
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
        s = cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
        # Environment wins, so tokens can live in a secret manager instead.
        s.telegram_token = os.environ.get("TELEGRAM_BOT_TOKEN", s.telegram_token)
        s.chat_id = os.environ.get("JARVIS_TELEGRAM_CHAT_ID", s.chat_id)
        return s

    def save(self, path: Optional[Path] = None) -> Path:
        p = path or settings_path()
        _write_private(p, json.dumps(asdict(self), indent=2))
        return p


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(path, 0o600)


def parse_time(value: str) -> Tuple[int, int]:
    """``"7:30"`` / ``"07:30"`` / ``"7"`` -> ``(7, 30)``."""
    text = value.strip().lower()
    pm = text.endswith("pm")
    am = text.endswith("am")
    text = text.removesuffix("pm").removesuffix("am").strip()
    parts = text.split(":")
    try:
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 else 0
    except ValueError:
        raise ValueError(f"Invalid time '{value}', use HH:MM") from None
    if pm and hour < 12:
        hour += 12
    if am and hour == 12:
        hour = 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Invalid time '{value}', use HH:MM")
    return hour, minute


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------


class TelegramError(RuntimeError):
    """Telegram API call failed; message is safe to show (no token)."""


def _tg_call(token: str, method: str, payload: Optional[Dict[str, Any]] = None) -> Any:
    import httpx

    if not token:
        raise TelegramError("No Telegram bot token configured")
    url = f"{TELEGRAM_API}/bot{token}/{method}"
    try:
        resp = httpx.post(url, json=payload or {}, timeout=15.0)
    except httpx.HTTPError as exc:
        raise TelegramError(
            f"Could not reach Telegram ({type(exc).__name__})"
        ) from None
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code >= 300 or not data.get("ok"):
        desc = data.get("description") or f"HTTP {resp.status_code}"
        raise TelegramError(f"Telegram {method} failed: {desc}")
    return data["result"]


def get_bot(token: str) -> Dict[str, Any]:
    """Validate the token; returns the bot's user object."""
    return _tg_call(token, "getMe")


def discover_chats(token: str) -> List[Dict[str, Any]]:
    """Chats that have messaged the bot recently, newest first."""
    updates = _tg_call(token, "getUpdates", {"timeout": 0, "limit": 100})
    seen: Dict[str, Dict[str, Any]] = {}
    for upd in updates:
        msg = upd.get("message") or upd.get("edited_message") or {}
        chat = msg.get("chat")
        if not chat:
            continue
        name = (
            chat.get("username")
            or " ".join(p for p in (chat.get("first_name"), chat.get("last_name")) if p)
            or chat.get("title")
            or ""
        )
        seen[str(chat["id"])] = {
            "id": str(chat["id"]),
            "name": name,
            "type": chat.get("type", ""),
        }
    return list(reversed(list(seen.values())))


def _chunks(text: str, size: int = TELEGRAM_MAX_LEN) -> List[str]:
    """Split on line boundaries where possible."""
    out: List[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        while len(line) > size:
            if current:
                out.append(current)
                current = ""
            out.append(line[:size])
            line = line[size:]
        if len(current) + len(line) > size:
            out.append(current)
            current = ""
        current += line
    if current.strip():
        out.append(current)
    return out


def send_telegram(token: str, chat_id: str, text: str) -> int:
    """Send *text* (plain, chunked). Returns the number of messages sent."""
    if not chat_id:
        raise TelegramError("No Telegram chat id configured")
    parts = _chunks(text.strip())
    if not parts:
        raise TelegramError("Refusing to send an empty message")
    for part in parts:
        _tg_call(
            token,
            "sendMessage",
            {"chat_id": chat_id, "text": part, "disable_web_page_preview": True},
        )
    return len(parts)


# ---------------------------------------------------------------------------
# Briefing content
# ---------------------------------------------------------------------------


def fallback_briefing(store: LifeStore) -> str:
    """Compact brief straight from the database (no model)."""
    d = store.dashboard(days=14)
    today = store.today()
    lines = [f"Good morning. {d['weekday']} {d['today']}."]

    def fmt(t: Dict[str, Any]) -> str:
        est = f" (~{t['estimate_min']}min)" if t.get("estimate_min") else ""
        return f"#{t['id']} {t['title']}{est}"

    candidates = sorted(d["overdue"] + d["due_today"], key=lambda t: t["priority"])
    if candidates:
        lines += ["", "TOP 3 today:"] + [f"- {fmt(t)}" for t in candidates[:3]]
    if d["overdue"]:
        lines += ["", "OVERDUE:"]
        for t in d["overdue"]:
            days = (today - date.fromisoformat(t["due"])).days
            lines.append(f"- {fmt(t)}, {days}d late")
    soon = [t for t in d["upcoming"]]
    if soon:
        lines += ["", "COMING UP:"] + [f"- {t['due']} {fmt(t)}" for t in soon[:6]]
    if d["stalled_goals"]:
        lines += ["", "STALLED GOALS (need a next action):"]
        lines += [f"- {g['title']}" for g in d["stalled_goals"]]
    pending = [h for h in d["habits"] if not h["done_today"]]
    if pending:
        h = max(pending, key=lambda h: h.get("streak", 0))
        lines += ["", f"HABIT: {h['name']} (streak {h['streak']})"]
    if len(lines) == 1:
        lines.append("Nothing scheduled. Good day to move a goal forward.")
    lines += ["", "Reply on your computer with: jarvis life done <id>"]
    return "\n".join(lines)


def agent_briefing(store: LifeStore) -> str:
    """Ask the chief-of-staff agent for the briefing."""
    from openjarvis.core.config import load_config
    from openjarvis.sdk import Jarvis

    config = load_config()
    persona_dir = _config_dir() / "personas" / "life-os"
    if (persona_dir / "SOUL.md").exists():
        config.memory_files.persona_name = "life-os"
    today = store.today()
    prompt = BRIEFING_PROMPT.format(weekday=today.strftime("%A"), today=today)
    with Jarvis(config=config) as j:
        text = j.ask(prompt, agent="orchestrator", tools=BRIEFING_TOOLS)
    text = (text or "").strip()
    if not text:
        raise RuntimeError("Agent returned an empty briefing")
    return text


def build_briefing(
    store: LifeStore,
    use_agent: bool = True,
    agent_fn: Optional[Callable[[LifeStore], str]] = None,
) -> Tuple[str, str]:
    """Return ``(text, source)`` where source is ``agent`` or ``fallback``."""
    if use_agent:
        try:
            return (agent_fn or agent_briefing)(store), "agent"
        except Exception as exc:  # noqa: BLE001 - always deliver something
            text = fallback_briefing(store)
            note = f"\n\n(Agent unavailable: {type(exc).__name__}. Basic brief.)"
            return text + note, "fallback"
    return fallback_briefing(store), "fallback"


# ---------------------------------------------------------------------------
# Scheduling (cron)
# ---------------------------------------------------------------------------


def briefing_command() -> str:
    """Shell command cron runs, using this exact interpreter."""
    home = shlex.quote(str(_config_dir()))
    env_file = shlex.quote(str(env_path()))
    log = shlex.quote(str(log_path()))
    py = shlex.quote(sys.executable)
    return (
        f"mkdir -p {shlex.quote(str(log_path().parent))}; "
        f"[ -f {env_file} ] && set -a && . {env_file} && set +a; "
        f"OPENJARVIS_HOME={home} {py} -m openjarvis.cli life briefing send "
        f">> {log} 2>&1"
    )


def cron_line(hour: int, minute: int) -> str:
    return f"{minute} {hour} * * * {briefing_command()} {CRON_MARKER}"


Runner = Callable[[List[str], Optional[str]], Tuple[int, str]]


def _run(cmd: List[str], stdin: Optional[str] = None) -> Tuple[int, str]:
    proc = subprocess.run(cmd, input=stdin, capture_output=True, text=True)
    return proc.returncode, proc.stdout


def _current_crontab(runner: Runner) -> List[str]:
    code, out = runner(["crontab", "-l"], None)
    if code != 0:  # "no crontab for user"
        return []
    return out.splitlines()


def install_cron(hour: int, minute: int, runner: Runner = _run) -> str:
    """Add or replace the briefing line. Returns the installed line."""
    lines = [ln for ln in _current_crontab(runner) if CRON_MARKER not in ln]
    line = cron_line(hour, minute)
    lines.append(line)
    code, _ = runner(["crontab", "-"], "\n".join(lines) + "\n")
    if code != 0:
        raise RuntimeError("crontab refused the new schedule")
    return line


def remove_cron(runner: Runner = _run) -> bool:
    lines = _current_crontab(runner)
    kept = [ln for ln in lines if CRON_MARKER not in ln]
    if len(kept) == len(lines):
        return False
    code, _ = runner(["crontab", "-"], "\n".join(kept) + "\n" if kept else "")
    if code != 0:
        raise RuntimeError("crontab refused the update")
    return True


def cron_installed(runner: Runner = _run) -> Optional[str]:
    for ln in _current_crontab(runner):
        if CRON_MARKER in ln:
            return ln
    return None


def write_env_file(keys: List[str]) -> List[str]:
    """Persist selected env vars (e.g. API keys) for cron. Returns names saved."""
    saved = {k: os.environ[k] for k in keys if os.environ.get(k)}
    if not saved:
        return []
    body = "".join(f"{k}={shlex.quote(v)}\n" for k, v in saved.items())
    _write_private(env_path(), body)
    return sorted(saved)
