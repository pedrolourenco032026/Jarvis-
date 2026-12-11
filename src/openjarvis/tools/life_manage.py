"""life_manage — goals, tasks, habits and reviews for the Life OS agent."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.life.store import (
    LifeError,
    LifeStore,
    format_dashboard,
    format_goal,
    format_habit,
    format_task,
)
from openjarvis.tools._stubs import BaseTool, ToolSpec

_ACTIONS = [
    "dashboard",
    "add_task",
    "update_task",
    "complete_task",
    "drop_task",
    "list_tasks",
    "add_goal",
    "update_goal",
    "list_goals",
    "add_habit",
    "log_habit",
    "list_habits",
    "add_review",
    "list_reviews",
]

_DESCRIPTION = """Personal life manager: goals, tasks, recurring admin, habits, reviews.
Actions:
- dashboard: overdue, today, next 7 days, inbox, goals (+stalled), habits. Start here.
- add_task(title, area?, due?, priority?, goal_id?, recurrence?, notes?, estimate_min?)
- update_task(id, any task field) / complete_task(id) / drop_task(id)
- list_tasks(view=open|today|overdue|upcoming|inbox|done|all, area?, goal_id?, days?)
- add_goal(title, area?, why?, metric?, target_date?)
- update_goal(id, progress?, status?, title?, why?, metric?, target_date?)
- list_goals(status=active|paused|done|dropped|all)
- add_habit(name, cadence=daily|weekly, target?, goal_id?)
- log_habit(habit, day?) / list_habits
- add_review(kind=daily|weekly|monthly|quarterly|note, content)
- list_reviews(kind?, limit?)
Dates accept YYYY-MM-DD, today, tomorrow, +3d, 2w, 1m, weekday names, eow, eom.
Priority: 1 critical, 2 high, 3 normal, 4 someday. Areas: health, career, finance,
admin, home, relationships, learning, personal. Recurrence: daily, weekdays, weekly,
monthly, yearly, 'every N days|weeks|months' (completing schedules the next one)."""


@ToolRegistry.register("life_manage")
class LifeManageTool(BaseTool):
    """Single entry point onto :class:`LifeStore` for agents."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self._db_path = db_path

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="life_manage",
            description=_DESCRIPTION,
            parameters={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": _ACTIONS},
                    "id": {
                        "type": "integer",
                        "description": "Task or goal id for update/complete/drop.",
                    },
                    "title": {"type": "string"},
                    "notes": {"type": "string"},
                    "area": {"type": "string"},
                    "due": {"type": "string"},
                    "priority": {"type": "integer", "minimum": 1, "maximum": 4},
                    "goal_id": {"type": "integer"},
                    "recurrence": {"type": "string"},
                    "estimate_min": {"type": "integer"},
                    "view": {
                        "type": "string",
                        "enum": [
                            "open",
                            "today",
                            "overdue",
                            "upcoming",
                            "inbox",
                            "done",
                            "all",
                        ],
                    },
                    "days": {"type": "integer"},
                    "why": {"type": "string"},
                    "metric": {"type": "string"},
                    "target_date": {"type": "string"},
                    "progress": {"type": "integer", "minimum": 0, "maximum": 100},
                    "status": {"type": "string"},
                    "name": {"type": "string", "description": "Habit name."},
                    "habit": {
                        "type": "string",
                        "description": "Habit name or id to log.",
                    },
                    "cadence": {"type": "string", "enum": ["daily", "weekly"]},
                    "target": {"type": "integer"},
                    "day": {"type": "string"},
                    "kind": {"type": "string"},
                    "content": {"type": "string"},
                    "limit": {"type": "integer"},
                    "format": {
                        "type": "string",
                        "enum": ["text", "json"],
                        "description": "Output format (default text).",
                    },
                },
                "required": ["action"],
            },
            category="productivity",
        )

    def _ok(self, content: str, data: Any = None) -> ToolResult:
        meta: Dict[str, Any] = {}
        if data is not None:
            meta["data"] = data
        return ToolResult(
            tool_name="life_manage", success=True, content=content, metadata=meta
        )

    def _err(self, message: str) -> ToolResult:
        return ToolResult(tool_name="life_manage", success=False, content=message)

    def execute(self, **params: Any) -> ToolResult:
        action = params.get("action", "dashboard")
        try:
            with LifeStore(self._db_path) as store:
                result = self._dispatch(store, action, params)
        except LifeError as exc:
            return self._err(str(exc))
        except (TypeError, ValueError) as exc:
            return self._err(f"Invalid input for {action}: {exc}")
        if params.get("format") == "json":
            data = result.metadata.get("data")
            if data is not None:
                result.content = json.dumps(data, default=str, indent=2)
        return result

    def _dispatch(self, store: LifeStore, action: str, p: Dict[str, Any]) -> ToolResult:
        today = store.today()
        if action == "dashboard":
            d = store.dashboard(days=int(p.get("days") or 7))
            return self._ok(format_dashboard(d, today), d)

        if action == "add_task":
            t = store.add_task(
                p.get("title", ""),
                area=p.get("area"),
                due=p.get("due"),
                priority=p.get("priority"),
                goal_id=p.get("goal_id"),
                recurrence=p.get("recurrence"),
                notes=p.get("notes", ""),
                estimate_min=p.get("estimate_min"),
            )
            return self._ok("Added task " + format_task(t, today), t)

        if action == "update_task":
            tid = self._require_id(p)
            fields = {
                k: p.get(k)
                for k in (
                    "title",
                    "notes",
                    "area",
                    "due",
                    "priority",
                    "goal_id",
                    "recurrence",
                    "estimate_min",
                )
                if k in p
            }
            t = store.update_task(tid, **fields)
            return self._ok("Updated task " + format_task(t, today), t)

        if action == "complete_task":
            res = store.complete_task(self._require_id(p))
            msg = f"Done: #{res['task']['id']} {res['task']['title']}"
            if res["next"]:
                msg += f"\nNext occurrence scheduled: {format_task(res['next'], today)}"
            return self._ok(msg, res)

        if action == "drop_task":
            t = store.drop_task(self._require_id(p))
            return self._ok(f"Dropped: #{t['id']} {t['title']}", t)

        if action == "list_tasks":
            tasks = store.list_tasks(
                view=p.get("view") or "open",
                area=p.get("area"),
                goal_id=p.get("goal_id"),
                days=int(p.get("days") or 7),
                limit=int(p.get("limit") or 100),
            )
            text = "\n".join(format_task(t, today) for t in tasks) or "(no tasks)"
            return self._ok(text, tasks)

        if action == "add_goal":
            g = store.add_goal(
                p.get("title", ""),
                area=p.get("area"),
                why=p.get("why", ""),
                metric=p.get("metric", ""),
                target_date=p.get("target_date"),
            )
            return self._ok(
                "Added goal "
                + format_goal(g)
                + "\nTip: add at least one concrete next-action task with goal_id="
                + str(g["id"]),
                g,
            )

        if action == "update_goal":
            gid = self._require_id(p)
            fields = {
                k: p.get(k)
                for k in (
                    "title",
                    "area",
                    "why",
                    "metric",
                    "target_date",
                    "progress",
                    "status",
                )
                if k in p
            }
            g = store.update_goal(gid, **fields)
            return self._ok("Updated goal " + format_goal(g), g)

        if action == "list_goals":
            goals = store.list_goals(p.get("status") or "active")
            text = "\n".join(format_goal(g) for g in goals) or "(no goals)"
            return self._ok(text, goals)

        if action == "add_habit":
            h = store.add_habit(
                p.get("name") or p.get("title") or "",
                cadence=p.get("cadence") or "daily",
                target=int(p.get("target") or 1),
                goal_id=p.get("goal_id"),
            )
            return self._ok(f"Added habit #{h['id']} {h['name']} ({h['cadence']})", h)

        if action == "log_habit":
            ref = p.get("habit") or p.get("name") or p.get("id")
            if ref in (None, ""):
                raise LifeError("log_habit needs 'habit' (name or id)")
            h = store.log_habit(ref, day=p.get("day"), note=p.get("notes", ""))
            return self._ok("Logged " + format_habit(h), h)

        if action == "list_habits":
            habits = store.habit_status()
            text = "\n".join(format_habit(h) for h in habits) or "(no habits)"
            return self._ok(text, habits)

        if action == "add_review":
            r = store.add_review(p.get("kind") or "daily", p.get("content", ""))
            return self._ok(f"Saved {r['kind']} review for {r['day']}", r)

        if action == "list_reviews":
            reviews = store.list_reviews(p.get("kind"), int(p.get("limit") or 5))
            text = (
                "\n\n".join(
                    f"[{r['kind']} {r['day']}]\n{r['content']}" for r in reviews
                )
                or "(no reviews)"
            )
            return self._ok(text, reviews)

        raise LifeError(f"Unknown action '{action}'. Use one of: {', '.join(_ACTIONS)}")

    @staticmethod
    def _require_id(p: Dict[str, Any]) -> int:
        if p.get("id") in (None, ""):
            raise LifeError("This action needs 'id'")
        return int(p["id"])


__all__ = ["LifeManageTool"]
