Build a complete, production-ready Discord bot named "SweetBot" using Python, ready to deploy for free 24/7 on Render (Web Service tier) with UptimeRobot pinging, using Electron Hub's free OpenAI-compatible LLM API.

Generate all required files and a concise `README.md` with step-by-step setup instructions for Discord Developer Portal, Electron Hub, GitHub, Render, and UptimeRobot.

Technical Requirements:
1. Libraries: `discord.py`, `openai` (pointing `base_url` to `https://api.electronhub.ai/v1` by default), and `flask`.
2. Render Keep-Alive: Run a lightweight Flask web server in a background daemon thread bound to `0.0.0.0` and `os.environ.get("PORT", 8080)` returning HTTP 200 on `/` so UptimeRobot can ping it every 5 minutes without Render sleeping.
3. Discord Bot Logic:
   - Enable `message_content` intent.
   - Ignore messages from bots.
   - Trigger ONLY when `@SweetBot` (`bot.user in message.mentions`) is mentioned.
   - Strip `<@BOT_ID>` and `<@!BOT_ID>` from the message content before sending to the LLM.
   - Keep lightweight per-channel short-term memory (last 6 messages) in a dictionary so follow-up roasts have context.
   - Show typing indicator (`async with message.channel.typing():`) while awaiting the API, and safely split or truncate replies if they exceed Discord's 2000-character limit.
4. LLM & Persona:
   - Read `DISCORD_TOKEN`, `LLM_API_KEY` (Electron Hub key starting with `ek-`), `OPENAI_BASE_URL` (default to `https://api.electronhub.ai/v1`), `PRIMARY_MODEL` (default to `deepseek-v4.1-flash:free`), and `FALLBACK_MODEL` (default to `gpt-oss-120b:free`) from environment variables so any `:free` uncensored model from Electron Hub's catalog can be swapped without editing code.
   - Include retry/fallback logic: if `PRIMARY_MODEL` returns a rate-limit or capacity error, automatically retry once with `FALLBACK_MODEL`.
   - Set SweetBot's system prompt to be relentlessly sarcastic, rude, and brutally honest—roasting the user's question first with dry wit and Discord slang before giving a sharp, accurate answer, never breaking character or lecturing.
