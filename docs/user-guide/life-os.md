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
| Morning | `jarvis life plan` | Agent builds today's top 3 from tasks, goals, email and calendar |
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

## Automate it

Run the morning plan on a schedule and push it to your phone:

```bash
# 1. connect a channel (Telegram, WhatsApp, Slack…), see the Channels guide
# 2. schedule the routine
jarvis scheduler create "Run my daily plan routine and send it to me" \
  --type cron --value "30 7 * * *" \
  --agent orchestrator \
  --tools "life_manage,digest_collect,think,channel_send"
jarvis scheduler start
```

Or create the managed agent from the **Life Admin (Chief of Staff)** template
(`jarvis agents templates`), which runs the same routine daily at 07:30.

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
