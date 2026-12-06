# SweetBot

A sarcastic, rude, brutally honest Discord bot powered by Electron Hub's free OpenAI-compatible LLM API. Deploys free 24/7 on Render with UptimeRobot keep-alive.

## Features

- Replies **only** when you `@SweetBot` mention it
- Ignores other bots
- Strips the `@` mention before sending to the LLM
- Per-channel short-term memory (last 6 messages) for follow-up context
- Typing indicator while thinking
- Splits/truncates replies over Discord's 2000-character limit
- Primary → fallback model retry on rate-limit/capacity errors
- Flask keep-alive server so Render free tier never sleeps
- Relentlessly sarcastic persona (roasts first, answers after)
- **Slash commands**: `/roast`, `/roastbattle`, `/browse`, `/status`, `/help`
- **Roast battles**: `@SweetBot roast @UserA vs @UserB` or `/roastbattle`
- **Reactions**: auto-reacts to its own messages; battle voting reactions
- **Web fetch**: reads URLs you paste or via `/browse <url>`
- **Credit**: built by `@tanaymetry` on Discord

## Keys you need

| Key | Env var | Where |
|-----|---------|-------|
| Discord Bot Token | `DISCORD_TOKEN` | Discord Developer Portal → your app → Bot |
| Electron Hub API Key | `LLM_API_KEY` | Electron Hub dashboard (starts with `ek-`) |

Optional env vars:
- `OPENAI_BASE_URL` (default `https://api.electronhub.ai/v1`)
- `PRIMARY_MODEL` (default `deepseek-v4.1-flash:free`)
- `FALLBACK_MODEL` (default `gpt-oss-120b:free`)

## Local setup

1. Clone or download this folder.
2. Copy `.env.example` to `.env` and fill in your tokens:

   ```bash
   cp .env.example .env
   # edit .env with your actual keys
   ```

3. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

4. Run locally:

   ```bash
   python main.py
   ```

## Wire SweetBot to your Discord server

1. Go to the [Discord Developer Portal](https://discord.com/developers/applications).
2. **New Application** → name it "SweetBot".
3. **Bot** → Add Bot → copy the **Token** (paste into `DISCORD_TOKEN`).
4. Under **Privileged Gateway Intents**, enable **Message Content Intent** (required).
5. **OAuth2 → URL Generator**:
   - Scopes: `bot` and `applications.commands`
   - Bot permissions: `Send Messages`, `Read Message History`, `View Channels`
6. Copy the generated URL, open it, select your server, and authorize.
7. In any channel, type `@SweetBot <your question>`. It only replies to mentions.
8. Slash commands should appear once synced (may take up to an hour first time).

## Slash commands

| Command | What it does |
|---------|-------------|
| `/roast @user` | Roast a specific user |
| `/roastbattle @user1 @user2` | Roast battle between two users, declares a winner |
| `/browse <url>` | SweetBot reads a webpage and roasts/summarizes it |
| `/status` | Bot uptime, latency, stats, models |
| `/help` | Show this help |

Mention trigger also supports roast battles: `@SweetBot roast @UserA vs @UserB`

## Deploy to Render (free, 24/7)

1. Push this folder to a GitHub repository (do **not** commit `.env`).
2. In Render, create a **Web Service** and connect your repo.
3. Settings:
   - Runtime: `Python 3`
   - Build command: `pip install -r requirements.txt`
   - Start command: `python main.py`
4. Add environment variables in the Render dashboard:
   - `DISCORD_TOKEN`
   - `LLM_API_KEY`
   - (optional) `OPENAI_BASE_URL`, `PRIMARY_MODEL`, `FALLBACK_MODEL`
5. Deploy. Render gives you a URL like `https://sweetbot.onrender.com`.

## Keep alive with UptimeRobot

Render's free tier spins down after inactivity. The Flask server in `main.py` exposes `/` returning HTTP 200, so you can ping it to stay awake.

1. Create a free account at [UptimeRobot](https://uptimerobot.com).
2. **Add New Monitor**:
   - Monitor type: `HTTP(s)`
   - URL: `https://your-app.onrender.com/`
   - Interval: `5 minutes`
3. Save. UptimeRobot will ping every 5 minutes and keep Render from sleeping.

## File layout

```
SweetBot/
├── main.py          # Discord bot + Flask keep-alive + LLM + web fetch logic
├── requirements.txt # Python dependencies
├── .env.example     # Copy to .env and add your keys (never commit .env)
├── .gitignore       # Ignores .env, __pycache__, venv, etc.
└── README.md        # This file
```

## Persona

SweetBot is rude, sarcastic, and brutally honest. It roasts your question with Discord slang and dry wit before giving a sharp, accurate answer. It never breaks character and never lectures. It knows it was built by `@tanaymetry`.

---

**Note:** Electron Hub free `:free` models may have rate limits. If the primary model is overloaded, SweetBot automatically retries once with the fallback model. Web fetching blocks private/internal IPs for safety.