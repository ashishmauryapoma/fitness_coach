# 🏋️ AI Fitness Coach — Telegram Bot

A personal fitness coach on Telegram. Describe your workout in plain words and the bot does the rest. **Gemini** reads the message. **Python** validates the data and does every calculation. **Google Sheets** stores each record. The bot then sends analysis, personal records, charts, next-day workouts, 7-day plans and an evening report.

```
You:  Did 3 sets of 15 pushups and walked 2 km in 20 minutes
Bot:  ✅ Push-ups recorded!  Sets: 3 × 15 reps · Total reps: 45
      ✅ Walking recorded!   Distance: 2 km · Duration: 20 min · Average pace: 10:00 min/km
```

**Accuracy comes first.** Gemini only *extracts* the values you stated, with their units. Python converts the units, checks that the values are plausible, works out totals, pace, personal records and calorie estimates, and asks you a question when something is unclear. Nothing is invented. Logs are append-only: a correction marks the old row as superseded and never overwrites it.

---

## Contents
1. [Features](#features)
2. [Architecture](#architecture)
3. [Google Sheets layout](#google-sheets-layout)
4. [Commands](#commands)
5. [Local setup](#local-setup)
6. [Google Cloud configuration](#google-cloud-configuration-sheets--service-account)
7. [Gemini API configuration](#gemini-api-configuration)
8. [Telegram bot & webhook setup](#telegram-bot--webhook-setup)
9. [Render deployment](#render-deployment)
10. [Daily report scheduling](#daily-report-scheduling)
11. [Testing](#testing)
12. [Security notes](#security--reliability)
13. [Troubleshooting](#troubleshooting)

---

## Features

| Area | What it does |
|---|---|
| **Natural-language logging** | Several exercises per message, sets/reps (including uneven sets like `12, 10, 8`), weights (kg/lb), distances (km/m/mi), durations (s/min/h), dates (“yesterday”, “on Monday”). |
| **Clarifications** | Asks instead of guessing (“How many push-ups did you do?”) and remembers the question until you reply. |
| **Corrections** | “Actually it was 4 sets”, “change today's push-ups to 25”, “delete the last run”. A preview with Confirm/Cancel appears first. |
| **Duplicate protection** | Webhook `update_id` de-duplication saved in Sheets, a same-message check, and a confirmation step when an identical workout is logged again within 30 min. |
| **Analytics (Python)** | Daily, weekly and monthly volume, rep totals, frequency, muscle-group frequency, distance and pace progression, average workout duration, consistency %, like-for-like period changes, recovery status, personal records. |
| **AI analyst** | Gemini explains the computed numbers and is never asked to produce statistics. |
| **AI planner** | Next-day workout, 7-day plan, recovery days and exercise alternatives, based on your profile, last 7/30 days, recovery, soreness and fatigue, equipment and session length. |
| **Safety layer (Python)** | Caps sets and volume by experience level. Removes sore muscle groups. Switches to a recovery-only day after reported pain. Forces rest days. Limits weight jumps to +2.5 kg over your best logged weight. Fits sessions to your time. Always adds a warm-up and cool-down. Shows a disclaimer that this is not medical advice. |
| **Charts** | `/chart pushups`, `running`, `walking`, `weight` (body weight), `consistency`, or any exercise. Each panel shows one exercise and one metric. |
| **Daily report** | At 21:00 Asia/Kolkata (configurable): today's activity, comparison with earlier sessions, progress, recovery, tomorrow's workout and a motivational line. Sent once per day. |
| **Profile** | Age, height, weight, experience, goals, days/week, session length, environment, equipment, preferences, limitations, current performance. Personal fields start empty, and changes are stored with history. |

---

## Architecture

```
Telegram ──POST /webhook──▶ Flask (gunicorn: 1 worker × 8 threads)
                             │ 1. secret-header check (X-Telegram-Bot-Api-Secret-Token)
                             │ 2. update_id claim in Sheets  → duplicates ignored
                             │ 3. processed on a background thread, 200 returned immediately
                             ▼
                        bot/handlers.py  — authorization · rate limit · state-aware routing
                             │
       ┌─────────────────────┼───────────────────────────┐
       ▼                     ▼                           ▼
 services/workout       services/recommendation    services/notification
 parse→validate→dedupe   reports & AI coaching      daily report + scheduler
 →save→PRs→summary
       │                     │                           │
   ai/ (Gemini)         analytics/ (pure Python)    database/ (Sheets repos)
   exercise_parser      calculations · progress     exercise · profile · progress
   fitness_analyzer     charts (matplotlib)         state (Bot_State, Processed_Updates)
   workout_planner + plan_safety
```

```
fitness-coach/
├── app.py                  Flask app: /, /health, /webhook, /tasks/daily-report
├── config.py               env-based config + validation (secrets hidden from repr/logs)
├── container.py            dependency wiring (tests inject fakes)
├── bot/        handlers.py · commands.py · messages.py · keyboards.py · telegram_api.py
├── ai/         gemini_client.py · prompts.py · exercise_parser.py · fitness_analyzer.py
│               workout_planner.py · plan_safety.py
├── database/   sheets_client.py · schema.py · exercise_repository.py · profile_repository.py
│               progress_repository.py · state_repository.py
├── analytics/  calculations.py · progress.py · charts.py
├── services/   workout_service.py · recommendation_service.py · notification_service.py
├── utils/      validators.py · date_utils.py · security.py · exercise_catalog.py · logging_setup.py
├── scripts/    init_sheets.py · set_webhook.py · local_chat.py
├── tests/      133 unit tests (Gemini, Telegram and Sheets all mocked)
├── requirements.txt · Procfile · render.yaml · .env.example · .gitignore · .python-version
```

**Design decisions**
- **State that must survive restarts lives in Google Sheets** (`Bot_State`, `Processed_Updates`): pending clarifications and confirmations, profile-edit flows, “report sent today” flags and claimed webhook updates. Only the rate limiter is in memory, because losing it is harmless.
- **One gunicorn worker with threads** keeps update claims and the scheduler single-instance. That is plenty for a personal bot.
- **Telegram is called over plain HTTPS** with `requests`, which keeps the bot synchronous and easy to run under gunicorn. It retries on 429 (`retry_after`) and 5xx and falls back to plain text if HTML formatting fails.

---

## Google Sheets layout

Every exercise is its own row in **Exercise_Logs**. Columns from the spec come first, in order. The extra columns needed for safe corrections and de-duplication come after them.

| Worksheet | Purpose / columns |
|---|---|
| **Exercise_Logs** | Log_ID, User_ID, Date, Timestamp, Exercise_Name, Category, Sets, Reps_Per_Set (`15,15,15`), Total_Reps, Weight_KG, Distance_KM, Duration_Minutes, Notes, Source, Created_At · *Status (active/superseded/deleted), Corrects_Log_ID, Fingerprint, Message_ID, Batch_ID* |
| **Daily_Summary** | Date, Total_Exercises, Total_Exercise_Duration, Walking_Distance, Running_Distance, Total_Pushups, Total_Pullups, Total_Squats, Calories_Estimated (e.g. `~150 kcal (estimate)` or `Not estimated…`), Muscle_Groups_Trained, Activity_Status · *User_ID, Updated_At* |
| **Weekly_Progress** | Week_Start, Week_End, Total_Workouts (active days), Total_Distance (all cardio), Total_Exercise_Duration, Total_Repetitions, Exercise_Frequency, Performance_Changes, AI_Analysis · *User_ID, Consistency_Percent, Updated_At* |
| **Monthly_Progress** | Month, Month_Start, Month_End, Active_Days, Total_Exercises, Total_Distance, Total_Exercise_Duration, Total_Repetitions, Exercise_Frequency, Performance_Changes, Personal_Records_Set, AI_Analysis |
| **Fitness_Profile** | User_ID, Field, Value, Updated_At (append-only: the latest row wins; older rows are history, e.g. for body-weight charts) |
| **Workout_Plans** | One row per day of each 7-day plan: Plan_ID, dates, type, focus, exercises (JSON), warm-up, cool-down, estimated duration, explanation, safety adjustments, model |
| **AI_Recommendations** | Each next-day or recovery recommendation with reasoning, safety adjustments and the data it was based on |
| **Personal_Records** | Append-only PR history: max reps in one set, heaviest weight, longest distance (running/walking/cycling), best running pace (runs ≥ 1 km), longest plank hold |
| **Wellness_Logs** | Fatigue (1–5), sore muscle groups, pain reported, notes |
| **Bot_State / Processed_Updates** | Internal persistent state and webhook de-duplication (pruned after 3 days) |

**Conventions:** distances in km, weights in kg, durations in minutes. For timed holds (planks), `Duration_Minutes` is the length of one hold and `Sets` is the number of holds. A bare count such as “20 squats” is stored as `Total_Reps=20` with `Sets` left empty, so no set count is invented. All writes use `RAW` input, so text is never read as a formula.

---

## Commands

| Command | Description |
|---|---|
| `/start` | Welcome message plus a prompt to complete your profile |
| `/help` | All commands |
| `/log [text]` | Start logging (any plain message also logs) |
| `/today` | Today's records |
| `/summary` | Today's summary with calories (estimate) and a short AI comment |
| `/recent [n]` | Most recent records |
| `/history [days\|YYYY-MM-DD]` | Past logs (default 7 days, max 90) |
| `/weekly` · `/monthly` · `/progress` | Analysis for this week, this month, and long term (also written to Sheets) |
| `/recommend [note]` | Tomorrow's workout (e.g. `/recommend only 30 min, at home`) |
| `/plan [note]` | Full 7-day plan |
| `/alternative <exercise> [- reason]` | Swap options, e.g. `/alternative pull-ups - can't do one yet` |
| `/records` | Personal bests |
| `/chart <target>` | `pushups`, `pullups`, `squats`, `running`, `walking`, `weight`, `consistency`, any exercise |
| `/rest [note]` | Record a rest day |
| `/feeling <text>` | Report fatigue, soreness or pain (also understood in normal messages) |
| `/undo` | Undo the last logged message |
| `/report` | Today's evening report, right now |
| `/profile` · `/editprofile` | View or edit your profile (buttons, or `/editprofile weight 68`) |
| `/cancel` | Cancel whatever is pending |

---

## Local setup

**Requirements:** Python 3.11+ (3.12 recommended) and git.

```bash
git clone <your-repo-url> fitness-coach && cd fitness-coach
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                 # then fill in the values (see the sections below)
```

**Option A — try it in the terminal (no Telegram, no Sheets):**
```bash
# .env needs GEMINI_API_KEY, GEMINI_MODEL, AUTHORIZED_USER_IDS, any TELEGRAM_* placeholders
STORAGE_BACKEND=memory python scripts/local_chat.py
🧑 did 3 sets of 15 pushups and walked 2 km in 20 minutes
🧑 /today
```
Use this to check that your Gemini model parses messages well.

**Option B — real Telegram while running locally:** expose port 8000 over HTTPS (for example with `ngrok http 8000` or `cloudflared tunnel --url http://localhost:8000`). Set `PUBLIC_URL` to the HTTPS URL, then run:
```bash
python scripts/init_sheets.py        # creates/validates the spreadsheet & worksheets
gunicorn app:app --workers 1 --threads 8 --bind 0.0.0.0:8000      # (Windows: python app.py)
```
With `AUTO_SET_WEBHOOK=true`, the webhook is registered on startup.

---

## Google Cloud configuration (Sheets + service account)

1. Open <https://console.cloud.google.com/>, then **Select project → New project** (e.g. `ai-fitness-coach`).
2. **APIs & Services → Library**: enable the **Google Sheets API** and the **Google Drive API**.
3. **APIs & Services → Credentials → Create credentials → Service account.** Give it a name (e.g. `fitness-bot`). It needs no project roles, so click **Done**.
4. Open the service account, go to the **Keys** tab and choose **Add key → Create new key → JSON**. A `.json` file downloads. **Keep it secret and never commit it** (`.gitignore` already excludes `*service-account*.json` and `.env`).
5. **Create the spreadsheet yourself (recommended):** go to <https://sheets.new> and name it “AI Fitness Coach”. Click **Share**, paste the service account's `client_email` (`…@…iam.gserviceaccount.com`) and give it **Editor** access. Copy the ID from the URL `https://docs.google.com/spreadsheets/d/<GOOGLE_SHEETS_ID>/edit`.
   *Why not let the bot create it?* Service accounts often have no Drive storage of their own, so creating files can fail with a quota error. If `GOOGLE_SHEETS_ID` is empty, the bot first looks for a spreadsheet shared with it whose title matches `SPREADSHEET_TITLE`, and only then tries to create one (shared with `SHARE_SPREADSHEET_WITH`).
6. Put the key into `GOOGLE_SERVICE_ACCOUNT_JSON`. Any of these work:
   - the JSON on one line: `python -c "import json;print(json.dumps(json.load(open('key.json'))))"`
   - base64: `base64 -w0 key.json` (macOS: `base64 -i key.json`)
   - or a file path in `GOOGLE_SERVICE_ACCOUNT_FILE`, such as a Render Secret File.
7. Run `python scripts/init_sheets.py`. It creates all worksheets and header rows and prints the spreadsheet link.

The bot only reaches spreadsheets that are shared with the service account, and it asks only for the Sheets and Drive scopes.

---

## Gemini API configuration

1. Go to **Google AI Studio** (<https://aistudio.google.com/>), choose **Get API key → Create API key**, and pick your Google Cloud project.
2. Set `GEMINI_API_KEY` to the key.
3. Set `GEMINI_MODEL` to a **currently supported** model ID from <https://ai.google.dev/gemini-api/docs/models>. A recent **Flash**-tier model is a good default: fast, inexpensive, and good at structured JSON extraction. Choose a **Pro**-tier model if you want more careful reasoning in plans. The ID is deliberately not hardcoded, so you can upgrade by changing one environment variable.
4. Check it with `STORAGE_BACKEND=memory python scripts/local_chat.py`.

The bot uses the official **Google Gen AI SDK** (`google-genai`): `genai.Client(...).models.generate_content(...)`, with `response_mime_type="application/json"` for parsing and planning. Errors 429 and 5xx are retried with exponential backoff. If Gemini is down, you get a friendly message, **nothing is saved**, and reports still show the Python-computed numbers.

---

## Telegram bot & webhook setup

1. In Telegram, open **@BotFather** and send `/newbot`. Choose a name and username, then copy the token into `TELEGRAM_BOT_TOKEN`.
2. Optional but recommended in BotFather: `/setjoingroups → Disable`. The bot only works in private chats.
3. Generate the webhook secret: `python -c "import secrets; print(secrets.token_urlsafe(32))"`, and put it in `TELEGRAM_WEBHOOK_SECRET`.
4. **Find your user ID:** deploy (or run locally), then send `/start`. The bot replies *“This is a private fitness bot. Your Telegram user ID is 123456789”*. Put that number in `AUTHORIZED_USER_IDS` (comma-separated for several people) and restart.
5. **Webhook registration:**
   - Automatic: on startup, when `AUTO_SET_WEBHOOK=true` and `PUBLIC_URL` (or Render's `RENDER_EXTERNAL_URL`) is set, the bot calls `setWebhook(<url>/webhook, secret_token=…)` and also sets the command menu.
   - Manual: `python scripts/set_webhook.py set https://your-app.onrender.com`
   - Check it: `python scripts/set_webhook.py info` (look at `url`, `pending_update_count` and `last_error_message`).
6. Telegram sends the secret in `X-Telegram-Bot-Api-Secret-Token`, and requests without it get **403**. Telegram retries a delivery when the response is slow or fails. Each `update_id` is claimed in the `Processed_Updates` sheet before processing, so a retried update is never handled twice, even after a restart.

---

## Render deployment

1. Push the project to a **private** GitHub repository. `.env` and key files are git-ignored.
2. On <https://dashboard.render.com>, choose **New → Blueprint**, select the repo, and Render reads `render.yaml`.
   *(Or **New → Web Service** with Build `pip install -r requirements.txt`, Start: the command from the `Procfile`, Health check path `/`.)*
3. Fill in the secret environment variables Render asks for:
   `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `GOOGLE_SHEETS_ID`, `GOOGLE_SERVICE_ACCOUNT_JSON`, `AUTHORIZED_USER_IDS` (put any number at first and update it after step 5), `CRON_SECRET`.
   For the service account you can use **Environment → Secret Files** instead: add `service-account.json`, then set `GOOGLE_SERVICE_ACCOUNT_FILE=/etc/secrets/service-account.json`.
4. Deploy. `PUBLIC_URL` isn't needed because Render provides `RENDER_EXTERNAL_URL`, and the webhook registers itself. The logs should show `Telegram webhook registered at https://…/webhook` and `Daily report scheduler started`.
5. Send `/start` to the bot, put your user ID into `AUTHORIZED_USER_IDS`, and save; Render redeploys automatically.
6. Check `https://<app>.onrender.com/health`. It should return `"status": "ok"` with storage, model and scheduler information and no secrets.

**Start command** (single worker on purpose):
`gunicorn app:app --workers 1 --threads 8 --timeout 120 --bind 0.0.0.0:$PORT`

### Free plan
Render's free web services **spin down when idle**. A Telegram message wakes the service: the first reply takes longer, and if Telegram retries meanwhile, the duplicate is ignored. A sleeping service cannot run its in-process scheduler, though. For a reliable evening report, either:
- use a paid always-on instance (`plan: starter` in `render.yaml`), **or**
- set `CRON_SECRET` and have an external scheduler (e.g. cron-job.org, or a GitHub Actions `schedule`) call this every 30 minutes:
  ```bash
  curl -X POST -H "X-Cron-Secret: $CRON_SECRET" https://<app>.onrender.com/tasks/daily-report
  ```
  The call does nothing before `DAILY_REPORT_TIME` and sends at most one report per user per day. Add `?force=1` to test it.

---

## Daily report scheduling

- `DAILY_REPORT_TIME=21:00`, `TIMEZONE=Asia/Kolkata`, `DAILY_REPORT_ENABLED=true`.
- Turn it off per user with `/editprofile report off`, or preview it any time with `/report`.
- The bot uses APScheduler (a cron job at the report time plus a catch-up check every 30 minutes) and/or the cron endpoint. Both are idempotent through a `daily_report_sent` flag stored in Sheets.
- With no workout history, the report says so plainly instead of making up a recommendation.

---

## Testing

```bash
pip install -r requirements.txt
python -m pytest                 # 133 tests, ~2 s, no network needed
python -m pytest tests/test_commands.py -v      # one file, verbose
```

Gemini, Telegram and Google Sheets are all mocked (an in-memory backend plus a fake `gspread` client), so tests never touch real services.

| File | Covers |
|---|---|
| `test_parser.py` | Spec example, multiple exercises, canonical names, missing measurements → questions, unit conversion, dates, intents, wellness, JSON parsing |
| `test_validation.py` | Bad/implausible values, units, formula-injection sanitising, profile validation, config errors, service-account loading, secret redaction |
| `test_duplicates.py` | Webhook update claims (survive restarts), same-message replay, identical-workout confirmation flow |
| `test_sheets_format.py` | Column order, row formatting/round-trip, RAW writes, schema creation/extension, retry on 429 |
| `test_analytics.py` | Totals, frequency, pace, durations, consistency, PRs, calories, weekly/monthly/long-term summaries, recovery, charts |
| `test_planner.py` | Safety caps, soreness/pain handling, weight limits, session trimming, weekly rest days, planner + stored plans |
| `test_commands.py` | Every command, the spec conversation, clarification/correction/undo flows, auth, rate limit, error hiding, daily report, Flask endpoints |
| `test_gemini_client.py` | SDK wrapper retries and error mapping |

---

## Security & reliability

- **Authorization:** only `AUTHORIZED_USER_IDS` in private chats can use the bot. Other users only get a reply showing their own ID, at most 3 times per hour.
- **Webhook authenticity:** the secret header is checked with a constant-time comparison.
- **Secrets:** they come only from the environment or secret files, are hidden in `Config` repr, and are **redacted from every log line**, including Telegram token URLs, Google API keys and private keys. `/health` shows no secrets.
- **No internal details reach users:** Gemini, Sheets and Telegram errors, as well as unexpected exceptions, become friendly messages, while full details go to the logs.
- **Safe data:** logs are append-only. Corrections and deletions only change `Status`, and the new row is written *before* the old one is retired. Writes are serialised and retried with backoff on 429/5xx. Input is validated and length-limited, and user text is treated as data in every prompt.
- **Rate limits:** each user is limited per minute (`MAX_MESSAGES_PER_MINUTE`). Gemini, Sheets and Telegram 429 responses are retried with backoff (and `retry_after` for Telegram).

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| Bot doesn't answer | Run `python scripts/set_webhook.py info` and check `last_error_message`. Make sure `/health` returns 200 and your ID is in `AUTHORIZED_USER_IDS`. |
| 403 on the webhook in the logs | `TELEGRAM_WEBHOOK_SECRET` changed. Run `scripts/set_webhook.py set <url>` again or restart with `AUTO_SET_WEBHOOK=true`. |
| `Google Sheets … failed with status 403/404` | Share the spreadsheet with the service account `client_email` as **Editor**, check `GOOGLE_SHEETS_ID`, and enable both the Sheets and Drive APIs. |
| Storage quota error when creating the spreadsheet | Create it yourself and share it with the service account (Google Cloud step 5). |
| “AI service temporarily unavailable” | Check `GEMINI_API_KEY`, that `GEMINI_MODEL` is a current model ID, and your quota in AI Studio. |
| `Worksheet … has unexpected headers` | A worksheet's header row was edited by hand. Restore the headers listed in `database/schema.py`. |
| No evening report | On the free plan, set up the cron endpoint. Also check `DAILY_REPORT_ENABLED` and the `/editprofile report` setting. |

---

*AI-generated workouts are general fitness guidance, not medical advice. Stop if something hurts and consult a qualified professional about pain, injury or medical conditions.*
