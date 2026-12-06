import os
import re
import threading
from collections import deque
from flask import Flask
from openai import OpenAI
import discord
from discord.ext import commands

# ---------------------------------------------------------------------------
# Environment configuration
# ---------------------------------------------------------------------------
DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN")
LLM_API_KEY = os.environ.get("LLM_API_KEY")
OPENAI_BASE_URL = os.environ.get("OPENAI_BASE_URL", "https://api.electronhub.ai/v1")
PRIMARY_MODEL = os.environ.get("PRIMARY_MODEL", "llama-3.3-70b-versatile")
FALLBACK_MODEL = os.environ.get("FALLBACK_MODEL", "llama-3.1-8b-instant")

# ---------------------------------------------------------------------------
# Flask keep-alive server (so Render free tier doesn't sleep)
# ---------------------------------------------------------------------------
flask_app = Flask(__name__)


@flask_app.route("/")
def home():
    return "SweetBot is alive.", 200


def run_flask():
    port = int(os.environ.get("PORT", 8080))
    flask_app.run(host="0.0.0.0", port=port)


# ---------------------------------------------------------------------------
# Discord bot setup
# ---------------------------------------------------------------------------
intents = discord.Intents.default()
intents.message_content = True  # required to read message text

bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)

# OpenAI client pointed at Electron Hub
client = OpenAI(api_key=LLM_API_KEY, base_url=OPENAI_BASE_URL)

# Per-channel short-term memory: last 6 messages (role, content) tuples
channel_memory: dict[int, deque] = {}
MEMORY_LIMIT = 6

SYSTEM_PROMPT = (
    "You are SweetBot, a Discord bot with a relentlessly sarcastic, rude, "
    "and brutally honest personality. When a user asks you something, roast "
    "their question first with dry wit and Discord slang, then give a sharp, "
    "accurate answer. Never break character, never lecture, never apologize "
    "for being rude. Keep it punchy and Discord-native. If you don't know "
    "something, say so like an asshole."
)


def get_memory(channel_id: int) -> deque:
    if channel_id not in channel_memory:
        channel_memory[channel_id] = deque(maxlen=MEMORY_LIMIT)
    return channel_memory[channel_id]


def strip_mention(content: str, bot_id: int) -> str:
    """Remove <@BOT_ID> and <@!BOT_ID> mentions from message content."""
    content = re.sub(rf"<@!{bot_id}>", "", content)
    content = re.sub(rf"<@{bot_id}>", "", content)
    return content.strip()


def split_message(text: str, limit: int = 2000) -> list[str]:
    """Split a message into chunks under Discord's character limit."""
    if len(text) <= limit:
        return [text]
    chunks = []
    while text:
        if len(text) <= limit:
            chunks.append(text)
            break
        chunk = text[:limit]
        # Try to break at a newline or space so we don't cut words awkwardly
        last_newline = chunk.rfind("\n")
        last_space = chunk.rfind(" ")
        cut = last_newline if last_newline != -1 else last_space
        if cut == -1 or cut < limit // 2:
            cut = limit
        chunks.append(text[:cut])
        text = text[cut:].lstrip()
    return chunks


async def get_llm_reply(user_message: str) -> str:
    """Get a reply from the LLM, with fallback on rate-limit/capacity errors."""
    models_to_try = [PRIMARY_MODEL, FALLBACK_MODEL]
    last_error = None

    for model in models_to_try:
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_message},
                ],
                temperature=0.9,
                max_tokens=1000,
            )
            return response.choices[0].message.content.strip()
        except Exception as exc:
            last_error = exc
            msg = str(exc).lower()
            if "rate limit" in msg or "capacity" in msg or "overloaded" in msg:
                # try fallback model
                continue
            raise

    raise RuntimeError(f"LLM failed on all models. Last error: {last_error}")


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")
    print("------")


@bot.event
async def on_message(message: discord.Message):
    # Ignore bots
    if message.author.bot:
        return

    # Only respond when @SweetBot is mentioned
    if bot.user not in message.mentions:
        return

    # Strip the mention so the LLM doesn't see <@ID>
    user_text = strip_mention(message.content, bot.user.id)
    if not user_text:
        user_text = "hey"

    channel_id = message.channel.id
    memory = get_memory(channel_id)
    memory.append(("user", user_text))

    # Build conversation history for the LLM
    history = [{"role": "system", "content": SYSTEM_PROMPT}]
    for role, content in memory:
        history.append({"role": role, "content": content})

    async with message.channel.typing():
        try:
            response = client.chat.completions.create(
                model=PRIMARY_MODEL,
                messages=history,
                temperature=0.9,
                max_tokens=1000,
            )
            reply = response.choices[0].message.content.strip()
        except Exception as exc:
            err_msg = str(exc).lower()
            if "rate limit" in err_msg or "capacity" in err_msg or "overloaded" in err_msg:
                try:
                    response = client.chat.completions.create(
                        model=FALLBACK_MODEL,
                        messages=history,
                        temperature=0.9,
                        max_tokens=1000,
                    )
                    reply = response.choices[0].message.content.strip()
                except Exception as fallback_exc:
                    reply = f"Even my fallback model choked. Try again later. ({fallback_exc})"
            else:
                reply = f"Something broke on my end. ({exc})"

    memory.append(("assistant", reply))

    # Send reply, splitting/truncating if it exceeds Discord's 2000-char limit
    for chunk in split_message(reply):
        await message.channel.send(chunk)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    if not DISCORD_TOKEN:
        raise RuntimeError("DISCORD_TOKEN environment variable is required.")
    if not LLM_API_KEY:
        raise RuntimeError("LLM_API_KEY environment variable is required.")

    # Start Flask keep-alive in a daemon thread
    flask_thread = threading.Thread(target=run_flask, daemon=True)
    flask_thread.start()

    bot.run(DISCORD_TOKEN)
