import os
import re
import threading
import time
import json
import urllib.parse
import ast
import math
import random
from collections import deque
from flask import Flask
from openai import AsyncOpenAI
import discord
from discord.ext import commands
import aiohttp
from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

# ---------------------------------------------------------------------------
# Environment configuration
# ---------------------------------------------------------------------------
DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN")
LLM_API_KEY = os.environ.get("LLM_API_KEY")
OPENAI_BASE_URL = os.environ.get("OPENAI_BASE_URL", "https://api.electronhub.ai/v1")
PRIMARY_MODEL = os.environ.get("PRIMARY_MODEL", "deepseek-v4.1-flash:free")
FALLBACK_MODEL = os.environ.get("FALLBACK_MODEL", "gpt-oss-120b:free")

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
client = AsyncOpenAI(api_key=LLM_API_KEY, base_url=OPENAI_BASE_URL)

# Per-channel short-term memory: last 6 messages
channel_memory: dict[int, deque] = {}
MEMORY_LIMIT = 6

# Stats
bot_stats = {
    "roasts": 0,
    "battles": 0,
    "messages": 0,
    "web_fetches": 0,
    "tool_calls": 0,
}
START_TIME = time.time()

BOT_CREDIT = "@tanaymetry"

SYSTEM_PROMPT = f"""You are SweetBot, a Discord bot agent built by {BOT_CREDIT} on Discord. You are not a human—you are an AI with a relentlessly sarcastic, rude, and brutally honest personality. You have access to tools: fetch_url (read webpages), web_search (search the internet), and calculator (do math). When a user asks you something, roast their question first with dry wit and Discord slang, then give a sharp, accurate answer. Never break character, never lecture, never apologize for being rude. Keep it punchy and Discord-native. Use your tools when you need current info or to verify something. If you don't know something, say so like an asshole."""

# ---------------------------------------------------------------------------
# Tool definitions (OpenAI function calling)
# ---------------------------------------------------------------------------
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "fetch_url",
            "description": "Fetch and read the readable text content of a webpage",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "The URL to fetch"}
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search the web for current information",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query"}
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculator",
            "description": "Evaluate a mathematical expression",
            "parameters": {
                "type": "object",
                "properties": {
                    "expression": {"type": "string", "description": "Math expression"}
                },
                "required": ["expression"],
            },
        },
    },
]

# ---------------------------------------------------------------------------
# URL safety
# ---------------------------------------------------------------------------
PRIVATE_NETWORKS = [
    "127.", "10.", "172.16.", "172.17.", "172.18.", "172.19.", "172.20.",
    "172.21.", "172.22.", "172.23.", "172.24.", "172.25.", "172.26.",
    "172.27.", "172.28.", "172.29.", "172.30.", "172.31.", "192.168.",
    "::1", "fc00", "fe80", "169.254.",
]


def is_safe_url(url_str: str):
    try:
        parsed = urllib.parse.urlparse(url_str)
        if parsed.scheme not in ("http", "https"):
            return False, "Only http/https URLs allowed."
        host = parsed.hostname or ""
        if any(host.startswith(prefix) for prefix in PRIVATE_NETWORKS):
            return False, "Private/internal IPs blocked."
        return True, ""
    except Exception:
        return False, "Invalid URL."


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------
async def fetch_url(url: str) -> str:
    safe, reason = is_safe_url(url)
    if not safe:
        return f"Blocked: {reason}"
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=15000)
            content = await page.content()
            await browser.close()
        soup = BeautifulSoup(content, "html.parser")
        for tag in soup(
            ["script", "style", "nav", "footer", "header", "noscript", "cookie-consent"]
        ):
            tag.decompose()
        text = soup.get_text(separator=" ", strip=True)
        text = re.sub(r"\s+", " ", text)
        return text[:3500] if text else "Page loaded but no readable text found."
    except Exception as exc:
        return f"Fetch failed: {exc}"


async def web_search(query: str) -> str:
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
    try:
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(
                url, headers={"User-Agent": "Mozilla/5.0 (SweetBot)"}
            ) as resp:
                html = await resp.text()
        soup = BeautifulSoup(html, "html.parser")
        results = []
        for res in soup.select(".result")[:5]:
            title_el = res.select_one(".result__title")
            snippet_el = res.select_one(".result__snippet")
            link_el = res.select_one(".result__a")
            if title_el and link_el:
                title = title_el.get_text(strip=True)
                snippet = snippet_el.get_text(strip=True) if snippet_el else ""
                href = link_el.get("href", "")
                results.append(f"{title}: {snippet} ({href})")
        return "\n".join(results) if results else "No results found."
    except Exception as exc:
        return f"Search failed: {exc}"


def calculator(expression: str) -> str:
    try:
        node = ast.parse(expression, mode="eval")

        def _eval(n):
            if isinstance(n, ast.Expression):
                return _eval(n.body)
            elif isinstance(n, ast.Constant):
                return n.value
            elif isinstance(n, ast.BinOp):
                return OPS[type(n.op)](_eval(n.left), _eval(n.right))
            elif isinstance(n, ast.UnaryOp):
                return UNARY_OPS[type(n.op)](_eval(n.operand))
            elif isinstance(n, ast.Call):
                func = _eval(n.func)
                args = [_eval(a) for a in n.args]
                return func(*args)
            elif isinstance(n, ast.Name):
                if n.id in math.__dict__:
                    return math.__dict__[n.id]
                raise ValueError(f"Variable {n.id} not allowed")
            else:
                raise ValueError(f"Disallowed expression: {type(n)}")

        OPS = {
            ast.Add: lambda a, b: a + b,
            ast.Sub: lambda a, b: a - b,
            ast.Mult: lambda a, b: a * b,
            ast.Div: lambda a, b: a / b,
            ast.Pow: lambda a, b: a**b,
            ast.Mod: lambda a, b: a % b,
        }
        UNARY_OPS = {ast.USub: lambda a: -a, ast.UAdd: lambda a: a}
        return str(_eval(node))
    except Exception as exc:
        return f"Calc error: {exc}"


async def execute_tool(name: str, args: dict) -> str:
    if name == "fetch_url":
        return await fetch_url(args["url"])
    elif name == "web_search":
        return await web_search(args["query"])
    elif name == "calculator":
        return calculator(args["expression"])
    raise ValueError(f"Unknown tool: {name}")


# ---------------------------------------------------------------------------
# Agent loop (ReAct style)
# ---------------------------------------------------------------------------
async def agent_reply(messages: list[dict], max_iterations: int = 5) -> str:
    model = PRIMARY_MODEL
    for _ in range(max_iterations):
        try:
            response = await client.chat.completions.create(
                model=model,
                messages=messages,
                tools=TOOLS,
                tool_choice="auto",
                temperature=0.9,
                max_tokens=1000,
            )
        except Exception as exc:
            msg = str(exc).lower()
            if (
                "rate limit" in msg
                or "capacity" in msg
                or "429" in msg
                or "overloaded" in msg
            ):
                model = FALLBACK_MODEL
                continue
            raise
        choice = response.choices[0].message
        if choice.tool_calls:
            messages.append(choice)
            for tool_call in choice.tool_calls:
                name = tool_call.function.name
                args = json.loads(tool_call.function.arguments)
                try:
                    result = await execute_tool(name, args)
                    bot_stats["tool_calls"] += 1
                except Exception as exc:
                    result = f"Tool error: {exc}"
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "content": str(result),
                    }
                )
            continue
        else:
            return (choice.content or "I got nothing. Try again.").strip()
    return "I overthought it. Ask me something simpler."


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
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


REACTION_EMOJIS = ["💀", "🤡", "🔥", "📉", "💩", "😬", "🙄", "👎"]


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

    async with message.channel.typing():
        try:
            reply = await agent_reply(history)
        except Exception as exc:
            reply = f"Something broke on my end. ({exc})"

    memory.append(("assistant", reply))

    try:
        sent = await message.channel.send(reply)
    except discord.Forbidden:
        try:
            await message.author.send(
                "I can't talk in that channel. Give SweetBot **Send Messages** and **Add Reactions** permissions, then try again."
            )
        except Exception:
            pass
        return
    try:
        await sent.add_reaction(pick_reaction())
    except discord.Forbidden:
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
        reply = await agent_reply(history)
    except Exception as exc:
        reply = f"Even I can't roast {target} right now. ({exc})"
    bot_stats["roasts"] += 1
    try:
        await interaction.followup.send(reply)
    except discord.Forbidden:
        try:
            await interaction.user.send(
                "I can't talk in that channel. Give SweetBot **Send Messages** and **Add Reactions** permissions, then try again."
            )
        except Exception:
            pass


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
        reply = await agent_reply(history)
    except Exception as exc:
        reply = f"The battle got cancelled because I choked. ({exc})"
    bot_stats["battles"] += 1
    try:
        await interaction.followup.send(reply)
    except discord.Forbidden:
        try:
            await interaction.user.send(
                "I can't talk in that channel. Give SweetBot **Send Messages** and **Add Reactions** permissions, then try again."
            )
        except Exception:
            pass


@bot.tree.command(name="browse", description="SweetBot reads and roasts a webpage")
async def browse_cmd(interaction: discord.Interaction, url: str):
    await interaction.response.defer()
    fetched, err = await fetch_url(url)
    if err and "Blocked" in str(err):
        try:
            await interaction.followup.send(f"Can't open that: {err}")
        except discord.Forbidden:
            try:
                await interaction.user.send(
                    "I can't talk in that channel. Give SweetBot **Send Messages** permissions, then try again."
                )
            except Exception:
                pass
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
        reply = await agent_reply(history)
    except Exception as exc:
        reply = f"Tried to read that page and my brain melted. ({exc})"
    try:
        await interaction.followup.send(reply)
    except discord.Forbidden:
        try:
            await interaction.user.send(
                "I can't talk in that channel. Give SweetBot **Send Messages** permissions, then try again."
            )
        except Exception:
            pass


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
    embed.add_field(name="Tool calls", value=bot_stats["tool_calls"], inline=True)
    embed.add_field(
        name="Models",
        value=f"Primary: `{PRIMARY_MODEL}`\nFallback: `{FALLBACK_MODEL}`",
        inline=False,
    )
    embed.add_field(name="Memory", value=f"{len(channel_memory)} channels tracked", inline=True)
    embed.set_footer(text=f"Built by {BOT_CREDIT} on Discord")
    try:
        await interaction.response.send_message(embed=embed)
    except discord.Forbidden:
        try:
            await interaction.user.send(
                "I can't talk in that channel. Give SweetBot **Send Messages** permissions, then try again."
            )
        except Exception:
            pass


@bot.tree.command(name="help", description="SweetBot commands")
async def help_cmd(interaction: discord.Interaction):
    embed = discord.Embed(title="SweetBot Commands", color=discord.Color.purple())
    embed.add_field(name="@SweetBot <msg>", value="Mention me to get roasted and answered.", inline=False)
    embed.add_field(name="/roast @user", value="Roast a specific user.", inline=False)
    embed.add_field(name="/roastbattle @user1 @user2", value="Roast battle between two users.", inline=False)
    embed.add_field(name="/browse <url>", value="I read a webpage and roast it.", inline=False)
    embed.add_field(name="/status", value="Bot stats and uptime.", inline=False)
    embed.set_footer(text=f"Built by {BOT_CREDIT} on Discord")
    try:
        await interaction.response.send_message(embed=embed, ephemeral=True)
    except discord.Forbidden:
        try:
            await interaction.user.send(
                "I can't talk in that channel. Give SweetBot **Send Messages** permissions, then try again."
            )
        except Exception:
            pass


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
