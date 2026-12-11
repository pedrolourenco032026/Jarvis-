# Life OS — your personal chief of staff

Life OS turns OpenJarvis into an agent that tracks your **goals, tasks, habits
and life admin**, plans your day, and runs your weekly review. Everything lives
in one SQLite file (`~/.openjarvis/life.db`) shared by the CLI, the agent and
scheduled runs.

## Setup (2 minutes)

```bash
jarvis life setup                    # persona files + database
jarvis init --preset life-os --force # Claude-powered config
export ANTHROPIC_API_KEY=sk-ant-...  # or edit the preset to use Ollama
jarvis connect gdrive                # optional: Gmail + Calendar + Google Tasks
```

Then tell it who you are and what you want:

```bash
jarvis life talk "I'm a product manager in Lisbon. 2027 goals: run a half
marathon by May, save a 6-month emergency fund, get promoted to senior PM.
Rent is due on the 1st, car insurance renews every March."
```

The agent creates goals with metrics and target dates, breaks each into first
actions, sets up recurring admin, and stores durable facts in your profile
(`~/.openjarvis/personas/life-os/USER.md`).

## Daily use

| When | Command | What happens |
|---|---|---|
| Anytime | `jarvis life` | Instant dashboard: overdue, today, next 7 days, inbox, goals, stalled goals, habits |
| Anytime | `jarvis life add Renew passport -d +3w -a admin -p 2` | Capture a task (no model call) |
| Anytime | `jarvis life done 4 7` | Complete tasks; recurring ones reschedule themselves |
| Morning | `jarvis life plan` | Agent builds today's top 3 from tasks, goals, email and calendar (or get it on Telegram, below) |
| Evening | `jarvis life checkin` | Agent closes the day, reschedules leftovers, logs habits |
| Sunday | `jarvis life review` | Weekly review: progress, inbox zero, stalled goals, next week's top 3 |
| Anything | `jarvis life talk "..."` / `jarvis chat` | Free conversation with the same persona and tools |

### Capture cheat sheet

```bash
jarvis life add Pay rent -d 2027-01-01 -r monthly -a finance -p 1
jarvis life add Gym session -r "every 2 days" -a health
jarvis life add Draft promo case -g 3 -e 90 -d fri
jarvis life edit 12 -d next week -p 2
jarvis life tasks -v overdue
jarvis life goal add Run a half marathon -a health --metric "sub 2h" --by 2027-05-01 --why "energy"
jarvis life goal update 1 --progress 40
jarvis life habit add Gym --weekly --target 3
jarvis life habit log gym
jarvis life note -k weekly "Good week; shipped the roadmap"
```

**Dates:** `YYYY-MM-DD`, `today`, `tomorrow`, `+3d`, `2w`, `1m`, `1y`,
weekday names (`fri`), `next week`, `eow`, `eom`, `none` (clears).
**Priorities:** 1 critical, 2 high, 3 normal, 4 someday.
**Areas:** health, career, finance, admin, home, relationships, learning, personal.
**Recurrence:** daily, weekdays, weekly, monthly, yearly, `every N days|weeks|months`.

## Morning briefing on Telegram

```bash
jarvis life briefing setup --time 07:30
```

The setup walks you through it:

1. Create a bot: message **@BotFather** in Telegram, send `/newbot`, paste the
   token when asked (hidden input; or pass `--token`).
2. Open the link it prints (`t.me/<your_bot>`) and press **Start**, then press
   Enter. Your chat id is detected automatically.
3. A test message arrives, and a cron job is installed to send the briefing
   every day at that time (this machine's local time).

Each morning the agent reads your dashboard, pulls email/calendar if connected,
captures new commitments as tasks, gives stalled goals a next action, saves a
daily review and sends you: top 3 for today, overdue items with a decision,
calendar, upcoming admin deadlines, a habit nudge. If the model is
unreachable you still get a basic brief built straight from your task database.

| Command | What it does |
|---|---|
| `jarvis life briefing send` | Send today's briefing now |
| `jarvis life briefing send --dry-run` | Print it without sending |
| `jarvis life briefing status` | Bot, chat, time, schedule, log path |
| `jarvis life briefing setup --time 06:45` | Change the time (re-run anytime) |
| `jarvis life briefing setup --no-agent` | Basic brief only, no model call |
| `jarvis life briefing disable` | Remove the schedule |

Notes:

* The computer must be on at briefing time (cron). For an always-on setup run
  it on a small server or Raspberry Pi.
* The bot token is stored in `~/.openjarvis/life_briefing.json` and model API
  keys from your shell (e.g. `ANTHROPIC_API_KEY`) in
  `~/.openjarvis/briefing.env`, both readable only by you (mode 600). Nothing
  secret goes into the crontab. `TELEGRAM_BOT_TOKEN` and
  `JARVIS_TELEGRAM_CHAT_ID` environment variables override the saved values.
* Output of each run is appended to `~/.openjarvis/logs/briefing.log`.
* macOS: if the job never fires, give `cron` Full Disk Access
  (System Settings → Privacy & Security). Windows: setup prints the
  `schtasks` command to use instead of cron.

## How it works

* **`life_manage` tool** — one tool, many actions (`dashboard`, `add_task`,
  `complete_task`, `add_goal`, `update_goal`, `log_habit`, `add_review`, …).
  Errors come back as readable messages so the model can correct itself.
* **Persona** (`~/.openjarvis/personas/life-os/SOUL.md`) — the operating
  manual: capture without asking, every goal needs a next action, max three
  priorities a day, never invent facts. Edit it to change behaviour.
* **Stalled goals** — any active goal with no open task is flagged; the agent
  proposes a concrete next action.
* **Privacy** — the database and persona stay on your machine. With the
  `life-os` preset the agent's prompts go to Anthropic; switch the preset to a
  local Ollama model to keep everything on-device.
