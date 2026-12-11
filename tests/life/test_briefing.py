"""Tests for the Telegram morning briefing (network and crontab mocked)."""

from __future__ import annotations

import stat
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest
from click.testing import CliRunner

from openjarvis.life import briefing as b
from openjarvis.life.store import LifeStore

TODAY = date(2026, 12, 11)


class FakeTelegram:
    """Stands in for httpx.post against the Bot API."""

    def __init__(self) -> None:
        self.sent: List[Dict[str, Any]] = []
        self.updates: List[Dict[str, Any]] = []
        self.valid_token = "123:abc"

    def post(self, url: str, json: Dict[str, Any], timeout: float) -> Any:
        token, method = url.split("/bot", 1)[1].split("/", 1)

        class R:
            def __init__(self, code: int, body: Dict[str, Any]) -> None:
                self.status_code = code
                self._body = body

            def json(self) -> Dict[str, Any]:
                return self._body

        if token != self.valid_token:
            return R(401, {"ok": False, "description": "Unauthorized"})
        if method == "getMe":
            return R(200, {"ok": True, "result": {"username": "my_jarvis_bot"}})
        if method == "getUpdates":
            return R(200, {"ok": True, "result": self.updates})
        if method == "sendMessage":
            self.sent.append(json)
            return R(200, {"ok": True, "result": {"message_id": len(self.sent)}})
        return R(404, {"ok": False, "description": "Not Found"})


@pytest.fixture
def tg(monkeypatch: pytest.MonkeyPatch) -> FakeTelegram:
    import httpx

    fake = FakeTelegram()
    monkeypatch.setattr(httpx, "post", fake.post)
    return fake


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    h = tmp_path / "home"
    monkeypatch.setenv("OPENJARVIS_HOME", str(h))
    for var in ("TELEGRAM_BOT_TOKEN", "JARVIS_TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(var, raising=False)
    return h


@pytest.fixture
def store(tmp_path: Path) -> LifeStore:
    s = LifeStore(tmp_path / "life.db", today_fn=lambda: TODAY)
    yield s
    s.close()


class FakeCrontab:
    def __init__(self, existing: str = "") -> None:
        self.content: Optional[str] = existing or None

    def __call__(self, cmd: List[str], stdin: Optional[str]) -> Tuple[int, str]:
        if cmd == ["crontab", "-l"]:
            if self.content is None:
                return 1, ""
            return 0, self.content
        if cmd == ["crontab", "-"]:
            self.content = stdin or ""
            return 0, ""
        raise AssertionError(cmd)


# ── pure helpers ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "expected"),
    [("07:30", (7, 30)), ("7", (7, 0)), ("6:45pm", (18, 45)), ("12am", (0, 0))],
)
def test_parse_time(text: str, expected: Tuple[int, int]) -> None:
    assert b.parse_time(text) == expected


@pytest.mark.parametrize("bad", ["25:00", "7:61", "soon"])
def test_parse_time_rejects(bad: str) -> None:
    with pytest.raises(ValueError):
        b.parse_time(bad)


def test_chunks_respect_limit_and_lines() -> None:
    text = "\n".join(f"line {i} " + "x" * 50 for i in range(200))
    parts = b._chunks(text, size=500)
    assert all(len(p) <= 500 for p in parts)
    assert "".join(parts) == text
    assert b._chunks("y" * 1200, size=500) == ["y" * 500, "y" * 500, "y" * 200]


def test_settings_saved_private(home: Path) -> None:
    path = b.BriefingSettings(telegram_token="t", chat_id="1").save()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert b.BriefingSettings.load().chat_id == "1"


def test_env_overrides_settings(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    b.BriefingSettings(telegram_token="file", chat_id="1").save()
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "env")
    assert b.BriefingSettings.load().telegram_token == "env"


# ── telegram ───────────────────────────────────────────────────────────────


def test_bad_token_error_hides_token(tg: FakeTelegram) -> None:
    with pytest.raises(b.TelegramError) as exc:
        b.get_bot("999:secret")
    assert "secret" not in str(exc.value) and "Unauthorized" in str(exc.value)


def test_discover_prefers_latest(tg: FakeTelegram) -> None:
    tg.updates = [
        {"message": {"chat": {"id": 1, "type": "private", "first_name": "Old"}}},
        {"message": {"chat": {"id": 2, "type": "private", "username": "me"}}},
    ]
    chats = b.discover_chats(tg.valid_token)
    assert [c["id"] for c in chats] == ["2", "1"] and chats[0]["name"] == "me"


def test_send_rejects_empty(tg: FakeTelegram) -> None:
    with pytest.raises(b.TelegramError):
        b.send_telegram(tg.valid_token, "1", "   ")
    with pytest.raises(b.TelegramError):
        b.send_telegram(tg.valid_token, "", "hi")


# ── content ────────────────────────────────────────────────────────────────


def test_fallback_briefing_content(store: LifeStore) -> None:
    store.add_task("Call dentist", due="2026-12-08", priority=2)
    store.add_task("Pay rent", due="today", priority=1, estimate_min=5)
    store.add_task("Renew passport", due="+5d")
    store.add_goal("Emergency fund")
    store.add_habit("Read")
    text = b.fallback_briefing(store)
    top = text.split("TOP 3 today:")[1].split("\n\n")[0]
    assert top.index("Pay rent") < top.index("Call dentist")  # by priority
    assert "3d late" in text and "Renew passport" in text
    assert "Emergency fund" in text and "HABIT: Read" in text


def test_build_briefing_falls_back_when_agent_fails(store: LifeStore) -> None:
    def boom(_: LifeStore) -> str:
        raise ConnectionError("no engine")

    text, source = b.build_briefing(store, agent_fn=boom)
    assert source == "fallback" and "Agent unavailable: ConnectionError" in text
    text, source = b.build_briefing(store, agent_fn=lambda s: "Hi from agent")
    assert (text, source) == ("Hi from agent", "agent")


# ── cron ───────────────────────────────────────────────────────────────────


def test_cron_install_is_idempotent_and_keeps_other_jobs(home: Path) -> None:
    cron = FakeCrontab("0 1 * * * backup.sh\n")
    b.install_cron(7, 30, runner=cron)
    b.install_cron(6, 15, runner=cron)
    lines = cron.content.strip().splitlines()
    assert lines[0] == "0 1 * * * backup.sh"
    ours = [ln for ln in lines if b.CRON_MARKER in ln]
    assert len(ours) == 1 and ours[0].startswith("15 6 * * * ")
    assert "life briefing send" in ours[0] and "123:abc" not in ours[0]
    assert b.cron_installed(runner=cron)
    assert b.remove_cron(runner=cron)
    assert cron.content.strip() == "0 1 * * * backup.sh"
    assert not b.remove_cron(runner=cron)


def test_cron_install_without_existing_crontab(home: Path) -> None:
    cron = FakeCrontab()
    b.install_cron(7, 0, runner=cron)
    assert cron.content.count(b.CRON_MARKER) == 1


def test_env_file_private(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test 'quoted'")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert b.write_env_file(["ANTHROPIC_API_KEY", "OPENAI_API_KEY"]) == [
        "ANTHROPIC_API_KEY"
    ]
    assert stat.S_IMODE(b.env_path().stat().st_mode) == 0o600


# ── CLI ────────────────────────────────────────────────────────────────────


def test_cli_setup_send_status_disable(
    home: Path, tg: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    from openjarvis.cli import cli

    cron = FakeCrontab()
    monkeypatch.setattr(b, "_run", cron)
    monkeypatch.setattr(b.install_cron, "__defaults__", (cron,))
    monkeypatch.setattr(b.remove_cron, "__defaults__", (cron,))
    monkeypatch.setattr(b.cron_installed, "__defaults__", (cron,))
    tg.updates = [
        {"message": {"chat": {"id": 42, "type": "private", "first_name": "Pedro"}}}
    ]
    runner = CliRunner()

    r = runner.invoke(
        cli, ["life", "briefing", "setup", "--token", "123:abc", "--time", "7:15"]
    )
    assert r.exit_code == 0, r.output
    assert "Bot OK: @my_jarvis_bot" in r.output and "(42)" in r.output
    assert tg.sent[0]["chat_id"] == "42" and "07:15" in tg.sent[0]["text"]
    assert "15 7 * * *" in cron.content

    # No model in tests: agent path fails, fallback brief is delivered.
    monkeypatch.setattr(
        b, "agent_briefing", lambda s: (_ for _ in ()).throw(RuntimeError("no engine"))
    )
    runner.invoke(cli, ["life", "add", "Pay", "rent", "-d", "today", "-p", "1"])
    r = runner.invoke(cli, ["life", "briefing", "send"])
    assert r.exit_code == 0, r.output
    assert "briefing sent (fallback" in r.output
    assert "Pay rent" in tg.sent[-1]["text"]

    r = runner.invoke(cli, ["life", "briefing", "send", "--dry-run", "--no-agent"])
    assert r.exit_code == 0 and "not sent" in r.output and len(tg.sent) == 2

    r = runner.invoke(cli, ["life", "briefing", "status"])
    assert "Schedule: installed" in r.output and "123:abc" not in r.output

    r = runner.invoke(cli, ["life", "briefing", "disable"])
    assert "Schedule removed." in r.output
    assert b.CRON_MARKER not in cron.content


def test_cli_setup_bad_token(home: Path, tg: FakeTelegram) -> None:
    from openjarvis.cli import cli

    r = CliRunner().invoke(
        cli, ["life", "briefing", "setup", "--token", "bad", "--no-schedule"]
    )
    assert r.exit_code != 0 and "Unauthorized" in r.output


def test_cli_setup_waits_for_first_message(home: Path, tg: FakeTelegram) -> None:
    from openjarvis.cli import cli

    r = CliRunner().invoke(
        cli,
        ["life", "briefing", "setup", "--token", "123:abc", "--no-schedule"],
        input="\n",
    )
    assert r.exit_code != 0
    assert "t.me/my_jarvis_bot" in r.output and "No messages found" in r.output
