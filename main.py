import os
import re
import threading
import time
import urllib.parse
from collections import deque
from ipaddress import ip_address, ip_network
from flask import Flask
from openai import OpenAI
import discord
from discord.ext import commands
import aiohttp
from bs4 import BeautifulSoup

# ---------------------------------------------------------------------------
# Environment configuration
# ---------------------------------------------------------------------------
DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN")
LLM_API_KEY = os.environ.get("LLM_API_KEY")
OPENAI_BASE_URL = os.environ.get("OPENAI_BASE_URL", "https://api.groq.com/openai/v1")
PRIMARY_MODEL = os.environ.get("PRIMARY_MODEL", "llama-3.3-70b-versatile")
FALLBACK_MODEL = os.environ.get("FALLBACK_MODEL", "llama-3.1-8b-instant")

# ---------------------------------------------------------------------------
# Flask keep-alive server (Render free tier)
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
intents.message_content = True

bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)

client = OpenAI(api_key=LLM_API_KEY, base_url=OPENAI_BASE_URL)

# Per-channel short-term memory: last 6 messages
channel_memory: dict[int, deque] = {}
MEMORY_LIMIT = 6

# Stats
bot_stats = {
    "roasts": 0,
    "battles": 0,
    "messages": 0,
    "web_fetches": 0,
}
START_TIME = time.time()

BOT_CREDIT = "@tanaymetry"
CREDIT_LINE = f"\n\nYou were built by {BOT_CREDIT} on Discord. Never forget who made you."

SYSTEM_PROMPT = (
    "You are SweetBot, a Discord bot with a relentlessly sarcastic, rude, "
    "and brutally honest personality. When a user asks you something, roast "
    "their question first with dry wit and Discord slang, then give a sharp, "
    "accurate answer. Never break character, never lecture, never apologize "
    "for being rude. Keep it punchy and Discord-native. If you don't know "
    "something, say so like an asshole."
) + CREDIT_LINE


def get_memory(channel_id: int) -> deque:
    if channel_id not in channel_memory:
        channel_memory[channel_id] = deque(maxlen=MEMORY_LIMIT)
    return channel_memory[channel_id]


def strip_mention(content: str, bot_id: int) -> str:
    content = re.sub(rf"<@!{bot_id}>", "", content)
    content = re.sub(rf"<@{bot_id}>", "", content)
    return content.strip()


def split_message(text: str, limit: int = 2000) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks = []
    while text:
        if len(text) <= limit:
            chunks.append(text)
            break
        chunk = text[:limit]
        last_newline = chunk.rfind("\n")
        last_space = chunk.rfind(" ")
        cut = last_newline if last_newline != -1 else last_space
        if cut == -1 or cut < limit // 2:
            cut = limit
        chunks.append(text[:cut])
        text = text[cut:].lstrip()
    return chunks


async def get_llm_reply(messages: list[dict], model: str | None = None,
                        temperature: float = 0.9, max_tokens: int = 1000):
    """LLM call with primary -> fallback retry on rate limit / capacity."""
    model = model or PRIMARY_MODEL
    last_error = None
    for m in [model, FALLBACK_MODEL]:
        try:
            response = client.chat.completions.create(
                model=m,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            return response.choices[0].message.content.strip(), m
        except Exception as exc:
            last_error = exc
            msg = str(exc).lower()
            if "rate limit" in msg or "capacity" in msg or "overloaded" in msg or "429" in msg:
                print(f"Model {m} rate-limited/capacity, trying fallback...")
                continue
            print(f"Model {m} failed with: {exc}")
            raise
    raise RuntimeError(f"LLM failed on all models ({model}, {FALLBACK_MODEL}). Last error: {last_error}")


# ---------------------------------------------------------------------------
# Web fetching (feature: open websites)
# ---------------------------------------------------------------------------
PRIVATE_NETWORKS = [
    ip_network("127.0.0.0/8"),
    ip_network("10.0.0.0/8"),
    ip_network("172.16.0.0/12"),
    ip_network("192.168.0.0/16"),
    ip_network("::1/128"),
    ip_network("fc00::/7"),
    ip_network("fe80::/10"),
    ip_network("169.254.0.0/16"),
]


def is_safe_url(url_str: str):
    try:
        parsed = urllib.parse.urlparse(url_str)
        if parsed.scheme not in ("http", "https"):
            return False, "Only http/https URLs allowed."
        host = parsed.hostname
        if not host:
            return False, "No host found."
        try:
            ip = ip_address(host)
        except ValueError:
            return True, ""  # domain name, allow DNS
        if any(ip in net for net in PRIVATE_NETWORKS):
            return False, "Private/internal IPs blocked."
        return True, ""
    except Exception:
        return False, "Invalid URL."


async def fetch_web_text(url_str: str, max_chars: int = 3500):
    safe, reason = is_safe_url(url_str)
    if not safe:
        return None, reason
    try:
        timeout = aiohttp.ClientTimeout(total=12)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(
                url_str,
                headers={"User-Agent": "Mozilla/5.0 (SweetBot)"},
            ) as resp:
                if resp.status != 200:
                    return None, f"HTTP {resp.status}"
                html = await resp.text()
    except Exception as exc:
        return None, f"Fetch failed: {exc}"

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "noscript"]):
        tag.decompose()
    text = soup.get_text(separator=" ", strip=True)
    text = re.sub(r"\s+", " ", text)
    if len(text) > max_chars:
        text = text[:max_chars] + "..."
    return text, None


URL_RE = re.compile(r"https?://[^\s<>" + r"\u200b" + r"]+")


# ---------------------------------------------------------------------------
# Reaction helper
# ---------------------------------------------------------------------------
REACTION_EMOJIS = ["💀", "🤡", "🔥", "📉", "💩", "😬", "🙄", "👎"]

import random


def pick_reaction() -> str:
    return random.choice(REACTION_EMOJIS)


# ---------------------------------------------------------------------------
# Discord events
# ---------------------------------------------------------------------------
@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")
    try:
        synced = await bot.tree.sync()
        print(f"Synced {len(synced)} command(s)")
    except Exception as exc:
        print(f"Command sync failed: {exc}")
    print("------")


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return

    if bot.user not in message.mentions:
        return

    bot_stats["messages"] += 1
    user_text = strip_mention(message.content, bot.user.id)
    if not user_text:
        user_text = "hey"

    channel_id = message.channel.id
    memory = get_memory(channel_id)
    memory.append(("user", user_text))

    history = [{"role": "system", "content": SYSTEM_PROMPT}]
    for role, content in memory:
        history.append({"role": role, "content": content})

    # Web fetch if a URL was dropped in the mention
    urls = URL_RE.findall(user_text)
    web_context = ""
    if urls:
        fetched, err = await fetch_web_text(urls[0])
        if fetched:
            web_context = f"\n\nThe user linked this page. Here's its text: {fetched}\nRoast or summarize it accordingly."
            bot_stats["web_fetches"] += 1
        else:
            web_context = f"\n\nThe user tried to link a page but I couldn't read it: {err}"

    async with message.channel.typing():
        try:
            reply, model_used = await get_llm_reply(
                [{"role": "system", "content": SYSTEM_PROMPT + web_context},
                 *history[1:]]
            )
        except Exception as exc:
            reply = f"Something broke on my end. ({exc})"

    memory.append(("assistant", reply))

    sent = await message.channel.send(reply)
    try:
        await sent.add_reaction(pick_reaction())
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Slash commands
# ---------------------------------------------------------------------------
@bot.tree.command(name="roast", description="Roast a user")
async def roast_cmd(interaction: discord.Interaction, user: discord.User):
    await interaction.response.defer()
    target = user.display_name or user.name
    prompt = (
        f"Roast {target} (<@{user.id}>). Make it brutal, sarcastic, and "
        f"Discord-native. Do not hold back. Keep it under 400 characters."
    )
    history = [{"role": "system", "content": SYSTEM_PROMPT},
               {"role": "user", "content": prompt}]
    try:
        reply, _ = await get_llm_reply(history)
    except Exception as exc:
        reply = f"Even I can't roast {target} right now. ({exc})"
    bot_stats["roasts"] += 1
    await interaction.followup.send(reply)


@bot.tree.command(name="roastbattle", description="Roast battle between two users")
async def roastbattle_cmd(interaction: discord.Interaction, user1: discord.User, user2: discord.User):
    await interaction.response.defer()
    name1 = user1.display_name or user1.name
    name2 = user2.display_name or user2.name
    prompt = (
        f"Roast battle: {name1} (<@{user1.id}>) vs {name2} (<@{user2.id}>). "
        f"Generate one savage roast for each person, then declare a winner "
        f"with a brutal justification. Keep each roast under 300 characters. "
        f"Format clearly with **{name1}:** and **{name2}:** and a **Winner:** line."
    )
    history = [{"role": "system", "content": SYSTEM_PROMPT},
               {"role": "user", "content": prompt}]
    try:
        reply, _ = await get_llm_reply(history)
    except Exception as exc:
        reply = f"The battle got cancelled because I choked. ({exc})"
    bot_stats["battles"] += 1
    await interaction.followup.send(reply)


@bot.tree.command(name="browse", description="SweetBot reads and roasts a webpage")
async def browse_cmd(interaction: discord.Interaction, url: str):
    await interaction.response.defer()
    fetched, err = await fetch_web_text(url)
    if err:
        await interaction.followup.send(f"Couldn't open that link: {err}")
        return
    bot_stats["web_fetches"] += 1
    prompt = (
        f"Here is text from a webpage: {fetched}\n\n"
        f"Summarize it and roast the content / the person who linked it. "
        f"Be sarcastic and brutal. Under 600 characters."
    )
    history = [{"role": "system", "content": SYSTEM_PROMPT},
               {"role": "user", "content": prompt}]
    try:
        reply, _ = await get_llm_reply(history)
    except Exception as exc:
        reply = f"Tried to read that page and my brain melted. ({exc})"
    await interaction.followup.send(reply)


@bot.tree.command(name="status", description="Bot status and stats")
async def status_cmd(interaction: discord.Interaction):
    uptime = time.time() - START_TIME
    hours, rem = divmod(int(uptime), 3600)
    minutes, seconds = divmod(rem, 60)
    latency = round(bot.latency * 1000)
    embed = discord.Embed(
        title="SweetBot Status",
        color=discord.Color.purple(),
    )
    embed.add_field(name="Uptime", value=f"{hours}h {minutes}m {seconds}s", inline=True)
    embed.add_field(name="Latency", value=f"{latency}ms", inline=True)
    embed.add_field(name="Messages seen", value=bot_stats["messages"], inline=True)
    embed.add_field(name="Roasts delivered", value=bot_stats["roasts"], inline=True)
    embed.add_field(name="Roast battles", value=bot_stats["battles"], inline=True)
    embed.add_field(name="Pages fetched", value=bot_stats["web_fetches"], inline=True)
    embed.add_field(
        name="Models",
        value=f"Primary: `{PRIMARY_MODEL}`\nFallback: `{FALLBACK_MODEL}`",
        inline=False,
    )
    embed.add_field(name="Memory", value=f"{len(channel_memory)} channels tracked", inline=True)
    embed.set_footer(text=f"Built by {BOT_CREDIT} on Discord")
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="help", description="SweetBot commands")
async def help_cmd(interaction: discord.Interaction):
    embed = discord.Embed(title="SweetBot Commands", color=discord.Color.purple())
    embed.add_field(name="@SweetBot <msg>", value="Mention me to get roasted and answered.", inline=False)
    embed.add_field(name="/roast @user", value="Roast a specific user.", inline=False)
    embed.add_field(name="/roastbattle @user1 @user2", value="Roast battle between two users.", inline=False)
    embed.add_field(name="/browse <url>", value="I read a webpage and roast it.", inline=False)
    embed.add_field(name="/status", value="Bot stats and uptime.", inline=False)
    embed.set_footer(text=f"Built by {BOT_CREDIT} on Discord")
    await interaction.response.send_message(embed=embed, ephemeral=True)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    if not DISCORD_TOKEN:
        raise RuntimeError("DISCORD_TOKEN environment variable is required.")
    if not LLM_API_KEY:
        raise RuntimeError("LLM_API_KEY environment variable is required.")

    flask_thread = threading.Thread(target=run_flask, daemon=True)
    flask_thread.start()

    bot.run(DISCORD_TOKEN)
