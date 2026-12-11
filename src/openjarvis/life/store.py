"""SQLite-backed store for goals, tasks, habits and reviews.

The store is deliberately small and dependency-free so that every agent
(local or cloud model) and the ``jarvis life`` CLI share one source of truth
at ``~/.openjarvis/life.db``.

Design notes
------------
* Goals carry a *why* and a measurable *metric*; a goal with no open task is
  flagged as "stalled" in the dashboard — the single most useful nudge.
* Tasks have a priority (1 = critical … 4 = someday), an optional due date,
  an area of life, an optional parent goal and an optional recurrence.
  Completing a recurring task schedules the next occurrence.
* Habits are logged per day; streaks are computed on read.
* Reviews (daily / weekly / monthly) store free text so the agent can look
  back at what was decided.
"""

from __future__ import annotations

import calendar
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

AREAS = (
    "health",
    "career",
    "finance",
    "admin",
    "home",
    "relationships",
    "learning",
    "personal",
)

PRIORITY_LABELS = {1: "P1 critical", 2: "P2 high", 3: "P3 normal", 4: "P4 someday"}

_WEEKDAYS = {
    name: idx
    for idx, names in enumerate(
        [
            ("mon", "monday"),
            ("tue", "tues", "tuesday"),
            ("wed", "wednesday"),
            ("thu", "thur", "thurs", "thursday"),
            ("fri", "friday"),
            ("sat", "saturday"),
            ("sun", "sunday"),
        ]
    )
    for name in names
}

_REL_RE = re.compile(r"^\+?(\d+)\s*([dwmy])$")
_EVERY_RE = re.compile(r"^every\s+(\d+)\s*(day|days|week|weeks|month|months)$")

RECURRENCES = ("daily", "weekdays", "weekly", "monthly", "yearly")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    area TEXT NOT NULL DEFAULT 'personal',
    why TEXT NOT NULL DEFAULT '',
    metric TEXT NOT NULL DEFAULT '',
    target_date TEXT,
    progress INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    area TEXT NOT NULL DEFAULT 'admin',
    goal_id INTEGER REFERENCES goals(id) ON DELETE SET NULL,
    priority INTEGER NOT NULL DEFAULT 3,
    due TEXT,
    recurrence TEXT,
    estimate_min INTEGER,
    status TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_status_due ON tasks(status, due);
CREATE TABLE IF NOT EXISTS habits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    cadence TEXT NOT NULL DEFAULT 'daily',
    target INTEGER NOT NULL DEFAULT 1,
    goal_id INTEGER REFERENCES goals(id) ON DELETE SET NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS habit_logs (
    habit_id INTEGER NOT NULL REFERENCES habits(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (habit_id, day)
);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    day TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


class LifeError(ValueError):
    """Raised for invalid input; the message is safe to show the user."""


# ---------------------------------------------------------------------------
# Date helpers
# ---------------------------------------------------------------------------


def _add_months(d: date, months: int) -> date:
    month = d.month - 1 + months
    year = d.year + month // 12
    month = month % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def parse_due(value: Optional[str], today: date) -> Optional[str]:
    """Normalise a human due date into ISO ``YYYY-MM-DD``.

    Accepts ISO dates, ``today``, ``tomorrow``, ``+3d`` / ``2w`` / ``1m`` /
    ``1y``, weekday names (next occurrence, today excluded), ``next week``
    (next Monday), ``end of month`` / ``eom`` and ``none`` (clears the date).
    """
    if value is None:
        return None
    text = value.strip().lower()
    if text in ("", "none", "no", "null", "clear"):
        return None
    if text == "today":
        return today.isoformat()
    if text in ("tomorrow", "tmr", "tmrw"):
        return (today + timedelta(days=1)).isoformat()
    if text == "next week":
        return (today + timedelta(days=7 - today.weekday())).isoformat()
    if text in ("end of month", "eom"):
        last = calendar.monthrange(today.year, today.month)[1]
        return today.replace(day=last).isoformat()
    if text in ("end of week", "eow"):
        return (today + timedelta(days=(6 - today.weekday()) % 7)).isoformat()
    m = _REL_RE.match(text)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        if unit == "d":
            return (today + timedelta(days=n)).isoformat()
        if unit == "w":
            return (today + timedelta(weeks=n)).isoformat()
        if unit == "m":
            return _add_months(today, n).isoformat()
        return _add_months(today, 12 * n).isoformat()
    name = text.removeprefix("next ").removeprefix("this ")
    if name in _WEEKDAYS:
        delta = (_WEEKDAYS[name] - today.weekday()) % 7 or 7
        return (today + timedelta(days=delta)).isoformat()
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        raise LifeError(
            f"Could not understand date '{value}'. Use YYYY-MM-DD, today, "
            "tomorrow, +3d, 2w, a weekday name, eow or eom."
        ) from None


def _normalise_recurrence(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = value.strip().lower()
    if text in ("", "none", "no"):
        return None
    if text in RECURRENCES:
        return text
    m = _EVERY_RE.match(text)
    if m:
        unit = m.group(2).rstrip("s")
        return f"every {int(m.group(1))} {unit}"
    raise LifeError(
        f"Unknown recurrence '{value}'. Use daily, weekdays, weekly, monthly, "
        "yearly or 'every N days|weeks|months'."
    )


def next_occurrence(recurrence: str, base: date) -> date:
    """Return the next due date after *base* for *recurrence*."""
    if recurrence == "daily":
        return base + timedelta(days=1)
    if recurrence == "weekdays":
        nxt = base + timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += timedelta(days=1)
        return nxt
    if recurrence == "weekly":
        return base + timedelta(weeks=1)
    if recurrence == "monthly":
        return _add_months(base, 1)
    if recurrence == "yearly":
        return _add_months(base, 12)
    m = re.match(r"^every (\d+) (day|week|month)$", recurrence)
    if not m:
        raise LifeError(f"Unknown recurrence '{recurrence}'")
    n, unit = int(m.group(1)), m.group(2)
    if unit == "day":
        return base + timedelta(days=n)
    if unit == "week":
        return base + timedelta(weeks=n)
    return _add_months(base, n)


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------


def default_db_path() -> Path:
    from openjarvis.core.paths import get_config_dir

    return get_config_dir() / "life.db"


class LifeStore:
    """Goals, tasks, habits and reviews in one SQLite file."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        today_fn: Callable[[], date] | None = None,
    ) -> None:
        path = Path(db_path).expanduser() if db_path else default_db_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = path
        self._today_fn = today_fn or date.today
        self._conn = sqlite3.connect(str(path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    # -- infrastructure ---------------------------------------------------

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "LifeStore":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def today(self) -> date:
        return self._today_fn()

    @staticmethod
    def _now() -> str:
        return datetime.now().isoformat(timespec="seconds")

    @staticmethod
    def _area(value: Optional[str], default: str) -> str:
        area = (value or default).strip().lower()
        return area or default

    @staticmethod
    def _priority(value: Any) -> int:
        if value is None or value == "":
            return 3
        if isinstance(value, str):
            v = value.strip().lower().lstrip("p")
            mapping = {
                "critical": 1,
                "urgent": 1,
                "high": 2,
                "normal": 3,
                "medium": 3,
                "low": 4,
                "someday": 4,
            }
            if v in mapping:
                return mapping[v]
            value = v
        try:
            p = int(value)
        except (TypeError, ValueError):
            raise LifeError(f"Priority must be 1-4, got '{value}'") from None
        if p not in PRIORITY_LABELS:
            raise LifeError(f"Priority must be 1-4, got {p}")
        return p

    def _row(self, table: str, row_id: int) -> sqlite3.Row:
        row = self._conn.execute(
            f"SELECT * FROM {table} WHERE id = ?", (int(row_id),)
        ).fetchone()
        if row is None:
            raise LifeError(f"No {table[:-1]} with id {row_id}")
        return row

    # -- goals --------------------------------------------------------------

    def add_goal(
        self,
        title: str,
        area: Optional[str] = None,
        why: str = "",
        metric: str = "",
        target_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not title or not title.strip():
            raise LifeError("Goal title cannot be empty")
        now = self._now()
        cur = self._conn.execute(
            "INSERT INTO goals (title, area, why, metric, target_date, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                title.strip(),
                self._area(area, "personal"),
                why or "",
                metric or "",
                parse_due(target_date, self.today()),
                now,
                now,
            ),
        )
        self._conn.commit()
        return dict(self._row("goals", cur.lastrowid))

    def update_goal(self, goal_id: int, **fields: Any) -> Dict[str, Any]:
        self._row("goals", goal_id)
        allowed = {
            "title",
            "area",
            "why",
            "metric",
            "target_date",
            "progress",
            "status",
        }
        updates: Dict[str, Any] = {}
        for key, value in fields.items():
            if value is None or key not in allowed:
                continue
            if key == "target_date":
                value = parse_due(value, self.today())
            elif key == "progress":
                value = max(0, min(100, int(value)))
            elif key == "status":
                value = str(value).lower()
                if value not in ("active", "done", "dropped", "paused"):
                    raise LifeError("Goal status: active, paused, done or dropped")
            elif key == "area":
                value = self._area(value, "personal")
            updates[key] = value
        if updates.get("status") == "done":
            updates.setdefault("progress", 100)
        if updates:
            updates["updated_at"] = self._now()
            cols = ", ".join(f"{k} = ?" for k in updates)
            self._conn.execute(
                f"UPDATE goals SET {cols} WHERE id = ?",
                (*updates.values(), int(goal_id)),
            )
            self._conn.commit()
        return dict(self._row("goals", goal_id))

    def list_goals(self, status: Optional[str] = "active") -> List[Dict[str, Any]]:
        sql = (
            "SELECT g.*, "
            "(SELECT COUNT(*) FROM tasks t WHERE t.goal_id = g.id "
            " AND t.status = 'open') AS open_tasks, "
            "(SELECT COUNT(*) FROM tasks t WHERE t.goal_id = g.id "
            " AND t.status = 'done') AS done_tasks "
            "FROM goals g"
        )
        params: tuple = ()
        if status and status != "all":
            sql += " WHERE g.status = ?"
            params = (status,)
        sql += " ORDER BY g.status, COALESCE(g.target_date, '9999'), g.id"
        return [dict(r) for r in self._conn.execute(sql, params)]

    # -- tasks --------------------------------------------------------------

    def add_task(
        self,
        title: str,
        area: Optional[str] = None,
        due: Optional[str] = None,
        priority: Any = None,
        goal_id: Optional[int] = None,
        recurrence: Optional[str] = None,
        notes: str = "",
        estimate_min: Optional[int] = None,
    ) -> Dict[str, Any]:
        if not title or not title.strip():
            raise LifeError("Task title cannot be empty")
        default_area = "admin"
        if goal_id is not None:
            # Tasks under a goal inherit its area unless told otherwise.
            default_area = self._row("goals", goal_id)["area"]
        rec = _normalise_recurrence(recurrence)
        due_iso = parse_due(due, self.today())
        if rec and not due_iso:
            due_iso = self.today().isoformat()
        cur = self._conn.execute(
            "INSERT INTO tasks (title, notes, area, goal_id, priority, due, "
            "recurrence, estimate_min, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                title.strip(),
                notes or "",
                self._area(area, default_area),
                int(goal_id) if goal_id is not None else None,
                self._priority(priority),
                due_iso,
                rec,
                int(estimate_min) if estimate_min else None,
                self._now(),
            ),
        )
        self._conn.commit()
        return dict(self._row("tasks", cur.lastrowid))

    def update_task(self, task_id: int, **fields: Any) -> Dict[str, Any]:
        self._row("tasks", task_id)
        updates: Dict[str, Any] = {}
        for key, value in fields.items():
            if value is None:
                continue
            if key == "due":
                updates["due"] = parse_due(value, self.today())
            elif key == "priority":
                updates["priority"] = self._priority(value)
            elif key == "recurrence":
                updates["recurrence"] = _normalise_recurrence(value)
            elif key == "area":
                updates["area"] = self._area(value, "admin")
            elif key == "goal_id":
                if value in ("", 0, "0", "none"):
                    updates["goal_id"] = None
                else:
                    self._row("goals", value)
                    updates["goal_id"] = int(value)
            elif key in ("title", "notes"):
                updates[key] = str(value)
            elif key == "estimate_min":
                updates[key] = int(value) if value else None
        if updates:
            cols = ", ".join(f"{k} = ?" for k in updates)
            self._conn.execute(
                f"UPDATE tasks SET {cols} WHERE id = ?",
                (*updates.values(), int(task_id)),
            )
            self._conn.commit()
        return dict(self._row("tasks", task_id))

    def complete_task(self, task_id: int) -> Dict[str, Any]:
        """Mark done; for recurring tasks, schedule the next occurrence.

        Returns ``{"task": ..., "next": <new task or None>}``.
        """
        task = dict(self._row("tasks", task_id))
        if task["status"] != "open":
            raise LifeError(f"Task {task_id} is already {task['status']}")
        self._conn.execute(
            "UPDATE tasks SET status = 'done', completed_at = ? WHERE id = ?",
            (self._now(), int(task_id)),
        )
        nxt = None
        if task["recurrence"]:
            # Advance from the due date, but never schedule into the past.
            base = date.fromisoformat(task["due"]) if task["due"] else self.today()
            next_due = next_occurrence(task["recurrence"], base)
            while next_due <= self.today():
                next_due = next_occurrence(task["recurrence"], next_due)
            cur = self._conn.execute(
                "INSERT INTO tasks (title, notes, area, goal_id, priority, due, "
                "recurrence, estimate_min, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    task["title"],
                    task["notes"],
                    task["area"],
                    task["goal_id"],
                    task["priority"],
                    next_due.isoformat(),
                    task["recurrence"],
                    task["estimate_min"],
                    self._now(),
                ),
            )
            nxt = dict(self._row("tasks", cur.lastrowid))
        self._conn.commit()
        return {"task": dict(self._row("tasks", task_id)), "next": nxt}

    def drop_task(self, task_id: int) -> Dict[str, Any]:
        self._row("tasks", task_id)
        self._conn.execute(
            "UPDATE tasks SET status = 'dropped', completed_at = ? WHERE id = ?",
            (self._now(), int(task_id)),
        )
        self._conn.commit()
        return dict(self._row("tasks", task_id))

    def list_tasks(
        self,
        view: str = "open",
        area: Optional[str] = None,
        goal_id: Optional[int] = None,
        days: int = 7,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """List tasks.

        Views: ``open`` (all open), ``today`` (due today or overdue),
        ``overdue``, ``upcoming`` (due within *days*, excluding overdue),
        ``inbox`` (no due date and no goal), ``done`` (completed in the last
        *days*), ``all``.
        """
        today = self.today().isoformat()
        where: List[str] = []
        params: List[Any] = []
        view = (view or "open").lower()
        if view == "today":
            where += ["status = 'open'", "due IS NOT NULL", "due <= ?"]
            params.append(today)
        elif view == "overdue":
            where += ["status = 'open'", "due IS NOT NULL", "due < ?"]
            params.append(today)
        elif view == "upcoming":
            horizon = (self.today() + timedelta(days=int(days))).isoformat()
            where += ["status = 'open'", "due IS NOT NULL", "due >= ?", "due <= ?"]
            params += [today, horizon]
        elif view == "inbox":
            where += ["status = 'open'", "due IS NULL", "goal_id IS NULL"]
        elif view == "done":
            since = (self.today() - timedelta(days=int(days))).isoformat()
            where += ["status = 'done'", "completed_at >= ?"]
            params.append(since)
        elif view == "open":
            where.append("status = 'open'")
        elif view != "all":
            raise LifeError(
                "view must be one of: open, today, overdue, upcoming, inbox, done, all"
            )
        if area:
            where.append("area = ?")
            params.append(area.strip().lower())
        if goal_id is not None:
            where.append("goal_id = ?")
            params.append(int(goal_id))
        sql = "SELECT * FROM tasks"
        if where:
            sql += " WHERE " + " AND ".join(where)
        order = (
            "completed_at DESC"
            if view == "done"
            else "COALESCE(due, '9999-12-31'), priority, id"
        )
        sql += f" ORDER BY {order} LIMIT ?"
        params.append(int(limit))
        return [dict(r) for r in self._conn.execute(sql, params)]

    # -- habits -------------------------------------------------------------

    def add_habit(
        self,
        name: str,
        cadence: str = "daily",
        target: int = 1,
        goal_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        if not name or not name.strip():
            raise LifeError("Habit name cannot be empty")
        cadence = (cadence or "daily").lower()
        if cadence not in ("daily", "weekly"):
            raise LifeError("Habit cadence must be daily or weekly")
        if goal_id is not None:
            self._row("goals", goal_id)
        try:
            cur = self._conn.execute(
                "INSERT INTO habits (name, cadence, target, goal_id, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (name.strip(), cadence, max(1, int(target or 1)), goal_id, self._now()),
            )
        except sqlite3.IntegrityError:
            raise LifeError(f"Habit '{name}' already exists") from None
        self._conn.commit()
        return dict(self._row("habits", cur.lastrowid))

    def _habit_by_ref(self, ref: Any) -> sqlite3.Row:
        if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
            return self._row("habits", int(ref))
        row = self._conn.execute(
            "SELECT * FROM habits WHERE lower(name) = lower(?)", (str(ref),)
        ).fetchone()
        if row is None:
            raise LifeError(f"No habit named '{ref}'")
        return row

    def log_habit(
        self, habit: Any, day: Optional[str] = None, note: str = ""
    ) -> Dict[str, Any]:
        row = self._habit_by_ref(habit)
        day_iso = parse_due(day, self.today()) if day else self.today().isoformat()
        self._conn.execute(
            "INSERT OR REPLACE INTO habit_logs (habit_id, day, note) VALUES (?, ?, ?)",
            (row["id"], day_iso, note or ""),
        )
        self._conn.commit()
        return next(h for h in self.habit_status() if h["id"] == row["id"])

    def habit_status(self) -> List[Dict[str, Any]]:
        today = self.today()
        out: List[Dict[str, Any]] = []
        for h in self._conn.execute(
            "SELECT * FROM habits WHERE active = 1 ORDER BY id"
        ).fetchall():
            days = {
                date.fromisoformat(r["day"])
                for r in self._conn.execute(
                    "SELECT day FROM habit_logs WHERE habit_id = ?", (h["id"],)
                )
            }
            info = dict(h)
            info["done_today"] = today in days
            if h["cadence"] == "daily":
                # Streak counts back from today, or from yesterday if today
                # is not logged yet (so the streak isn't "broken" at 8am).
                cursor = today if today in days else today - timedelta(days=1)
                streak = 0
                while cursor in days:
                    streak += 1
                    cursor -= timedelta(days=1)
                info["streak"] = streak
                info["last_7"] = sum(
                    1 for i in range(7) if today - timedelta(days=i) in days
                )
            else:
                week_start = today - timedelta(days=today.weekday())
                info["this_week"] = sum(1 for d in days if d >= week_start)
                streak = 0
                ws = week_start - timedelta(weeks=1)
                if info["this_week"] >= h["target"]:
                    streak = 1
                while (
                    sum(1 for d in days if ws <= d < ws + timedelta(weeks=1))
                    >= h["target"]
                ):
                    streak += 1
                    ws -= timedelta(weeks=1)
                info["streak"] = streak
            out.append(info)
        return out

    # -- reviews ------------------------------------------------------------

    def add_review(self, kind: str, content: str) -> Dict[str, Any]:
        kind = (kind or "daily").lower()
        if kind not in ("daily", "weekly", "monthly", "quarterly", "note"):
            raise LifeError("Review kind: daily, weekly, monthly, quarterly, note")
        if not content or not content.strip():
            raise LifeError("Review content cannot be empty")
        cur = self._conn.execute(
            "INSERT INTO reviews (kind, day, content, created_at) VALUES (?, ?, ?, ?)",
            (kind, self.today().isoformat(), content.strip(), self._now()),
        )
        self._conn.commit()
        return dict(self._row("reviews", cur.lastrowid))

    def list_reviews(
        self, kind: Optional[str] = None, limit: int = 5
    ) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM reviews"
        params: List[Any] = []
        if kind:
            sql += " WHERE kind = ?"
            params.append(kind.lower())
        sql += " ORDER BY day DESC, id DESC LIMIT ?"
        params.append(int(limit))
        return [dict(r) for r in self._conn.execute(sql, params)]

    # -- dashboard ----------------------------------------------------------

    def dashboard(self, days: int = 7) -> Dict[str, Any]:
        """Everything the agent needs for a daily plan or weekly review."""
        goals = self.list_goals("active")
        return {
            "today": self.today().isoformat(),
            "weekday": self.today().strftime("%A"),
            "overdue": self.list_tasks("overdue"),
            "due_today": [
                t
                for t in self.list_tasks("today")
                if t["due"] == self.today().isoformat()
            ],
            "upcoming": [
                t
                for t in self.list_tasks("upcoming", days=days)
                if t["due"] != self.today().isoformat()
            ],
            "inbox": self.list_tasks("inbox"),
            "goals": goals,
            "stalled_goals": [g for g in goals if g["open_tasks"] == 0],
            "habits": self.habit_status(),
            "done_recently": self.list_tasks("done", days=days),
        }


# ---------------------------------------------------------------------------
# Text rendering (shared by the tool and the CLI)
# ---------------------------------------------------------------------------


def format_task(t: Dict[str, Any], today: Optional[date] = None) -> str:
    bits = [f"#{t['id']}", f"[P{t['priority']}]", t["title"]]
    meta = [t["area"]]
    if t.get("due"):
        tag = t["due"]
        if today is not None:
            delta = (date.fromisoformat(t["due"]) - today).days
            if delta < 0:
                tag += f" ({-delta}d overdue)"
            elif delta == 0:
                tag += " (today)"
            elif delta == 1:
                tag += " (tomorrow)"
        meta.append(f"due {tag}")
    if t.get("recurrence"):
        meta.append(f"repeats {t['recurrence']}")
    if t.get("goal_id"):
        meta.append(f"goal #{t['goal_id']}")
    if t.get("estimate_min"):
        meta.append(f"~{t['estimate_min']}min")
    if t.get("status") and t["status"] != "open":
        meta.append(t["status"])
    line = " ".join(bits) + " — " + ", ".join(meta)
    if t.get("notes"):
        line += f"\n    notes: {t['notes']}"
    return line


def format_goal(g: Dict[str, Any]) -> str:
    line = f"#{g['id']} {g['title']} — {g['area']}, {g['progress']}%"
    if g.get("target_date"):
        line += f", target {g['target_date']}"
    if g.get("status") and g["status"] != "active":
        line += f", {g['status']}"
    if "open_tasks" in g:
        line += f", {g['open_tasks']} open / {g['done_tasks']} done tasks"
    if g.get("metric"):
        line += f"\n    metric: {g['metric']}"
    if g.get("why"):
        line += f"\n    why: {g['why']}"
    return line


def format_habit(h: Dict[str, Any]) -> str:
    mark = "x" if h.get("done_today") else " "
    if h["cadence"] == "daily":
        return (
            f"[{mark}] #{h['id']} {h['name']} — streak {h['streak']}d, "
            f"{h['last_7']}/7 last week"
        )
    return (
        f"[{mark}] #{h['id']} {h['name']} — {h['this_week']}/{h['target']} "
        f"this week, streak {h['streak']}w"
    )


def _section(title: str, lines: Iterable[str]) -> str:
    items = list(lines)
    if not items:
        return ""
    return f"## {title}\n" + "\n".join(items) + "\n"


def format_dashboard(d: Dict[str, Any], today: date) -> str:
    parts = [f"# Life dashboard — {d['weekday']} {d['today']}\n"]
    parts.append(_section("Overdue", (format_task(t, today) for t in d["overdue"])))
    parts.append(_section("Due today", (format_task(t, today) for t in d["due_today"])))
    parts.append(
        _section("Next 7 days", (format_task(t, today) for t in d["upcoming"]))
    )
    parts.append(
        _section("Inbox (unscheduled)", (format_task(t, today) for t in d["inbox"]))
    )
    parts.append(_section("Active goals", (format_goal(g) for g in d["goals"])))
    if d["stalled_goals"]:
        parts.append(
            _section(
                "Stalled goals (no next action!)",
                (f"#{g['id']} {g['title']}" for g in d["stalled_goals"]),
            )
        )
    parts.append(_section("Habits", (format_habit(h) for h in d["habits"])))
    parts.append(
        _section(
            "Done in the last 7 days",
            (f"#{t['id']} {t['title']}" for t in d["done_recently"]),
        )
    )
    text = "\n".join(p for p in parts if p).strip()
    if text == parts[0].strip():
        text += "\n\nNothing tracked yet. Add a goal or task to get started."
    return text
