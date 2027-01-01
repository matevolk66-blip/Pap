import os
import random
import sqlite3
from datetime import datetime, timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# ================= CONFIGURATION =================
BOT_TOKEN = os.getenv("BOT_TOKEN", "9148411160:AAFI81J82UCpHLbH6I2jhtxi0Hu_Q8HXDaI")
ADMIN_IDS = {8492464653}  # Replace with your numeric Telegram user ID(s)
DB_PATH = "lucky_king_casino.db"
TOOLS_DIR = "tools"  # Drop any .py files here — they auto-appear in /exchange!
DEFAULT_TOOL_PRICE = 500  # Default coin price for newly detected .py files
DAILY_BONUS = 100
STARTING_COINS = 100
BET_PRESETS = [10, 25, 50, 100, 500]
# =================================================

NUM_EMOJIS = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]


def num_emoji(n: int) -> str:
    return NUM_EMOJIS[n - 1] if 1 <= n <= 10 else f"{n}."


def escape_md(text: str) -> str:
    """Escape characters that break Telegram legacy Markdown parsing."""
    if text is None:
        return ""
    text = str(text)
    for ch in ("_", "*", "`", "["):
        text = text.replace(ch, f"\\{ch}")
    return text


def pretty_tool_name(filename: str) -> str:
    """Convert 'my_cool_tool.py' -> 'My Cool Tool'."""
    base = os.path.splitext(filename)[0]
    return base.replace("_", " ").replace("-", " ").strip().title() or filename


# ================= DATABASE =================
def init_db():
    os.makedirs(TOOLS_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            coins INTEGER DEFAULT 100,
            games_played INTEGER DEFAULT 0,
            wins INTEGER DEFAULT 0,
            losses INTEGER DEFAULT 0,
            last_daily TEXT,
            is_banned INTEGER DEFAULT 0,
            ban_reason TEXT
        )
        """
    )
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS tool_meta (
            filename TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            price INTEGER NOT NULL,
            description TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def db_exec(query, params=(), fetchone=False, fetchall=False):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(query, params)
    res = None
    if fetchone:
        res = c.fetchone()
    elif fetchall:
        res = c.fetchall()
    conn.commit()
    conn.close()
    return res


def get_folder_tools() -> list[dict]:
    """
    Dynamically scan TOOLS_DIR for all .py files and return them in sorted order.
    Any custom name/price/description saved in SQLite (via /setprice or /settoolinfo)
    is automatically applied; otherwise defaults are used.
    """
    os.makedirs(TOOLS_DIR, exist_ok=True)
    py_files = sorted(
        f for f in os.listdir(TOOLS_DIR)
        if f.lower().endswith(".py") and os.path.isfile(os.path.join(TOOLS_DIR, f))
    )

    tools = []
    for filename in py_files:
        row = db_exec(
            "SELECT name, price, description FROM tool_meta WHERE filename = ?",
            (filename,),
            fetchone=True,
        )
        if row:
            name, price, desc = row
        else:
            name = pretty_tool_name(filename)
            price = DEFAULT_TOOL_PRICE
            desc = f"Python tool ({filename})"
            db_exec(
                "INSERT OR IGNORE INTO tool_meta (filename, name, price, description) VALUES (?, ?, ?, ?)",
                (filename, name, price, desc),
            )
        tools.append(
            {
                "filename": filename,
                "filepath": os.path.join(TOOLS_DIR, filename),
                "name": name,
                "price": price,
                "description": desc,
            }
        )
    return tools


def ensure_user(user) -> dict:
    row = db_exec(
        "SELECT user_id, username, coins, games_played, wins, losses, last_daily, is_banned, ban_reason "
        "FROM users WHERE user_id = ?",
        (user.id,),
        fetchone=True,
    )
    username = user.username or user.first_name or str(user.id)
    if not row:
        db_exec(
            "INSERT INTO users (user_id, username, coins) VALUES (?, ?, ?)",
            (user.id, username, STARTING_COINS),
        )
        return {
            "user_id": user.id,
            "username": username,
            "coins": STARTING_COINS,
            "games_played": 0,
            "wins": 0,
            "losses": 0,
            "last_daily": None,
            "is_banned": 0,
            "ban_reason": None,
        }
    if row[1] != username:
        db_exec("UPDATE users SET username = ? WHERE user_id = ?", (username, user.id))
    return {
        "user_id": row[0],
        "username": username,
        "coins": row[2],
        "games_played": row[3],
        "wins": row[4],
        "losses": row[5],
        "last_daily": row[6],
        "is_banned": row[7],
        "ban_reason": row[8],
    }


def resolve_target_user(identifier: str):
    if identifier.startswith("@"):
        uname = identifier[1:].lower()
        return db_exec(
            "SELECT user_id, username, coins FROM users WHERE LOWER(username) = ?",
            (uname,),
            fetchone=True,
        )
    if identifier.isdigit():
        return db_exec(
            "SELECT user_id, username, coins FROM users WHERE user_id = ?",
            (int(identifier),),
            fetchone=True,
        )
    return None


def record_game(user_id: int, coin_delta: int, won: bool):
    db_exec(
        """
        UPDATE users
        SET coins = coins + ?,
            games_played = games_played + 1,
            wins = wins + ?,
            losses = losses + ?
        WHERE user_id = ?
        """,
        (coin_delta, 1 if won else 0, 0 if won else 1, user_id),
    )


def not_enough_coins_msg(user_coins: int, needed_total: int) -> str:
    return (
        "❌ *NOT ENOUGH COINS* 😅\n\n"
        f"💰 You have: {user_coins:,}\n"
        f"💡 Need: {needed_total - user_coins:,} more coins\n\n"
        "🎮 Play games to win more coins!\n"
        "Tap a game button below — Good luck! 🍀"
    )


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


async def check_ban_message(update: Update) -> bool:
    u = ensure_user(update.effective_user)
    if u["is_banned"]:
        reason = u["ban_reason"] or "No reason provided"
        await update.message.reply_text(f"🚫 You are banned from this bot.\nReason: {reason}")
        return True
    return False


async def check_ban_query(query) -> bool:
    u = ensure_user(query.from_user)
    if u["is_banned"]:
        reason = u["ban_reason"] or "No reason provided"
        await query.answer("🚫 You are banned from this bot.", show_alert=True)
        await query.message.reply_text(f"🚫 You are banned from this bot.\nReason: {reason}")
        return True
    return False


# ================= KEYBOARDS =================
def main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🎲 Dice", callback_data="menu:dice"),
                InlineKeyboardButton("🪙 Coinflip", callback_data="menu:coinflip"),
                InlineKeyboardButton("🎡 Roulette", callback_data="menu:roulette"),
            ],
            [
                InlineKeyboardButton("🎰 Slots", callback_data="menu:slots"),
                InlineKeyboardButton("🃏 High/Low", callback_data="menu:highlow"),
            ],
            [
                InlineKeyboardButton("🔧 Py Tools Shop", callback_data="menu:exchange"),
                InlineKeyboardButton("🎁 Daily Bonus", callback_data="action:deposit"),
            ],
            [
                InlineKeyboardButton("💰 Wallet", callback_data="action:balance"),
                InlineKeyboardButton("🏆 Leaderboard", callback_data="action:leaderboard"),
                InlineKeyboardButton("⚠️ Rules", callback_data="action:reminder"),
            ],
        ]
    )


def back_home_keyboard(extra_rows=None) -> InlineKeyboardMarkup:
    rows = list(extra_rows) if extra_rows else []
    rows.append([InlineKeyboardButton("🏠 Main Menu", callback_data="menu:home")])
    return InlineKeyboardMarkup(rows)


def bet_selector_keyboard(game: str, selected_bet: int) -> InlineKeyboardMarkup:
    bet_row = [
        InlineKeyboardButton(
            f"{'✅ ' if b == selected_bet else ''}{b}",
            callback_data=f"setbet:{game}:{b}",
        )
        for b in BET_PRESETS
    ]

    choice_rows = []
    if game == "dice":
        choice_rows.append([
            InlineKeyboardButton(str(n), callback_data=f"play:dice:{selected_bet}:{n}")
            for n in range(1, 7)
        ])
    elif game == "coinflip":
        choice_rows.append([
            InlineKeyboardButton("🪙 Heads (x2)", callback_data=f"play:heads:{selected_bet}:0"),
            InlineKeyboardButton("🪙 Tails (x2)", callback_data=f"play:tails:{selected_bet}:0"),
        ])
    elif game == "roulette":
        choice_rows.append([
            InlineKeyboardButton("🔴 Red (x2)", callback_data=f"play:red:{selected_bet}:0"),
            InlineKeyboardButton("⚫ Black (x2)", callback_data=f"play:black:{selected_bet}:0"),
            InlineKeyboardButton("🟢 Green (x10)", callback_data=f"play:green:{selected_bet}:0"),
        ])
    elif game == "slots":
        choice_rows.append([
            InlineKeyboardButton(f"🎰 Spin ({selected_bet} coins)", callback_data=f"play:spin:{selected_bet}:0"),
        ])
    elif game == "highlow":
        choice_rows.append([
            InlineKeyboardButton("⬆️ High (>7, x2)", callback_data=f"play:high:{selected_bet}:0"),
            InlineKeyboardButton("⬇️ Low (<7, x2)", callback_data=f"play:low:{selected_bet}:0"),
            InlineKeyboardButton("⚖️ Equal (7, x5)", callback_data=f"play:equal:{selected_bet}:0"),
        ])

    choice_rows.append(bet_row)
    choice_rows.append([
        InlineKeyboardButton("✏️ Custom Bet", callback_data=f"custombet:{game}"),
        InlineKeyboardButton("🏠 Main Menu", callback_data="menu:home"),
    ])
    return InlineKeyboardMarkup(choice_rows)


def exchange_keyboard(tools: list[dict]) -> InlineKeyboardMarkup:
    rows = []
    for idx, tool in enumerate(tools, start=1):
        rows.append([
            InlineKeyboardButton(
                f"{num_emoji(idx)} Claim {tool['name']} ({tool['price']:,} coins)",
                callback_data=f"claim:{idx}",
            )
        ])
    rows.append([InlineKeyboardButton("🏠 Main Menu", callback_data="menu:home")])
    return InlineKeyboardMarkup(rows)


def build_home_text(u: dict) -> str:
    return (
        "🎰 *WELCOME TO LUCKY KING CASINO* 🎰\n\n"
        f"💰 Your Balance: *{u['coins']:,}* coins\n\n"
        "Tap any button below to play or claim Py Tools:"
    )


def build_game_text(game: str, u: dict, bet: int) -> str:
    header = f"💰 Balance: *{u['coins']:,}* coins | Selected Bet: *{bet:,}* coins\n\n"
    if game == "dice":
        return (
            "🎲 *DICE ROLL* 🎲\n\n"
            + header
            + "Pick a number (1–6). Match = *x5 your bet!*\n"
            "Or tap *Custom Bet* to type any amount."
        )
    if game == "coinflip":
        return (
            "🪙 *COIN FLIP — DOUBLE OR NOTHING!* 🪙\n\n"
            + header
            + "Heads or Tails? Win = *x2 your bet!* (50/50)"
        )
    if game == "roulette":
        return (
            "🎡 *ROULETTE WHEEL* 🎡\n\n"
            + header
            + "🔴 Red = x2 | ⚫ Black = x2 | 🟢 Green = x10"
        )
    if game == "slots":
        return (
            "🎰 *SLOTS — SPIN TO WIN!* 🎰\n\n"
            + header
            + "🍒🍒🍒 = x2 | 💎💎💎 = x10 | 7️⃣7️⃣7️⃣ = *x50!*\n"
            "⚠️ Minimum bet: 5 coins"
        )
    return (
        "🃏 *HIGH OR LOW* 🃏\n\n"
        + header
        + "I draw a card (1–13). Guess:\n"
        "⬆️ High (>7, x2) | ⬇️ Low (<7, x2) | ⚖️ Equal (7, x5)"
    )


def build_exchange_text(u: dict, tools: list[dict]) -> str:
    lines = [
        "🏪 *COIN EXCHANGE — Py Tools* 🔧\n",
        f"💰 Your coins: *{u['coins']:,}*\n",
        "📦 *AVAILABLE TOOLS:*\n",
    ]
    if not tools:
        lines.append("_No .py tools in the `tools/` folder yet._")
    else:
        for idx, tool in enumerate(tools, start=1):
            lines.append(
                f"{num_emoji(idx)} *{escape_md(tool['name'])}* — {tool['price']:,} coins\n"
                f"   → {escape_md(tool['description'])}\n"
            )
    lines.append("Tap a button below to claim the `.py` file automatically!")
    return "\n".join(lines)


# ================= GAME EXECUTION =================
def run_bet_logic(u: dict, action: str, amount: int, guess: int = 0) -> tuple[str, bool]:
    user_id = u["user_id"]
    bal = u["coins"]

    if action == "dice":
        roll = random.randint(1, 6)
        if guess == roll:
            profit = amount * 5
            record_game(user_id, profit, True)
            return (
                f"🎲 Rolled: *{roll}* | Your guess: *{guess}*\n"
                f"🎉 *YOU WIN +{profit:,} coins!* (x5)\n💰 Balance: {bal + profit:,} coins",
                True,
            )
        record_game(user_id, -amount, False)
        return (
            f"🎲 Rolled: *{roll}* | Your guess: *{guess}*\n"
            f"😔 You lost *{amount:,}* coins.\n💰 Balance: {bal - amount:,} coins",
            False,
        )

    if action in ("heads", "tails"):
        result = random.choice(["heads", "tails"])
        if action == result:
            record_game(user_id, amount, True)
            return (
                f"🪙 Coin landed on *{result.upper()}*!\n"
                f"🎉 *YOU WIN +{amount:,} coins!* (Total return: {amount * 2:,})\n💰 Balance: {bal + amount:,} coins",
                True,
            )
        record_game(user_id, -amount, False)
        return (
            f"🪙 Coin landed on *{result.upper()}*!\n"
            f"😔 You lost *{amount:,}* coins.\n💰 Balance: {bal - amount:,} coins",
            False,
        )

    if action in ("red", "black", "green"):
        spin = random.choices(["red", "black", "green"], weights=[18, 18, 1], k=1)[0]
        emoji_map = {"red": "🔴", "black": "⚫", "green": "🟢"}
        if action == spin:
            mult = 10 if spin == "green" else 2
            profit = amount * mult if spin == "green" else amount
            record_game(user_id, profit, True)
            return (
                f"🎡 Wheel landed on {emoji_map[spin]} *{spin.upper()}*!\n"
                f"🎉 *YOU WIN +{profit:,} coins!* (x{mult})\n💰 Balance: {bal + profit:,} coins",
                True,
            )
        record_game(user_id, -amount, False)
        return (
            f"🎡 Wheel landed on {emoji_map[spin]} *{spin.upper()}*!\n"
            f"😔 You lost *{amount:,}* coins.\n💰 Balance: {bal - amount:,} coins",
            False,
        )

    if action == "spin":
        symbols = ["🍒", "🍋", "🔔", "💎", "7️⃣"]
        weights = [35, 30, 20, 10, 5]
        reels = random.choices(symbols, weights=weights, k=3)
        reel_str = " | ".join(reels)
        if reels[0] == reels[1] == reels[2]:
            mult = 50 if reels[0] == "7️⃣" else (10 if reels[0] == "💎" else (2 if reels[0] == "🍒" else 3))
            profit = amount * mult
            record_game(user_id, profit, True)
            return (
                f"🎰 [ {reel_str} ]\n\n🎉 *JACKPOT x{mult}! YOU WIN +{profit:,} coins!*\n💰 Balance: {bal + profit:,} coins",
                True,
            )
        record_game(user_id, -amount, False)
        return (
            f"🎰 [ {reel_str} ]\n\n😔 No match! You lost *{amount:,}* coins.\n💰 Balance: {bal - amount:,} coins",
            False,
        )

    card = random.randint(1, 13)
    won = (
        (action == "high" and card > 7)
        or (action == "low" and card < 7)
        or (action == "equal" and card == 7)
    )
    if won:
        mult = 5 if action == "equal" else 2
        profit = amount * 5 if action == "equal" else amount
        record_game(user_id, profit, True)
        return (
            f"🃏 Card drawn: *{card}*\n"
            f"🎉 *YOU WIN +{profit:,} coins!* (x{mult})\n💰 Balance: {bal + profit:,} coins",
            True,
        )
    record_game(user_id, -amount, False)
    return (
        f"🃏 Card drawn: *{card}*\n"
        f"😔 You lost *{amount:,}* coins.\n💰 Balance: {bal - amount:,} coins",
        False,
    )


async def send_claimed_tool(chat_target, user_id: int, tool_num: int):
    u = db_exec(
        "SELECT user_id, username, coins FROM users WHERE user_id = ?",
        (user_id,),
        fetchone=True,
    )
    tools = get_folder_tools()
    if tool_num < 1 or tool_num > len(tools):
        await chat_target.reply_text("❌ Invalid tool number.", reply_markup=back_home_keyboard())
        return

    tool = tools[tool_num - 1]
    coins = u[2]
    if coins < tool["price"]:
        await chat_target.reply_text(
            not_enough_coins_msg(coins, tool["price"]),
            parse_mode="Markdown",
            reply_markup=back_home_keyboard(),
        )
        return

    if not os.path.isfile(tool["filepath"]):
        await chat_target.reply_text(
            f"❌ File `{escape_md(tool['filename'])}` was not found in `{TOOLS_DIR}/`.",
            parse_mode="Markdown",
            reply_markup=back_home_keyboard(),
        )
        return

    new_bal = coins - tool["price"]
    db_exec("UPDATE users SET coins = ? WHERE user_id = ?", (new_bal, user_id))
    caption = (
        "✅ *EXCHANGE SUCCESSFUL!* 🎉\n\n"
        f"🔧 Item: {escape_md(tool['name'])}\n"
        f"💰 Cost: {tool['price']:,} coins\n"
        f"💵 Remaining: {new_bal:,} coins\n\n"
        "Enjoy your new Py tool! 🔥"
    )
    with open(tool["filepath"], "rb") as f:
        await chat_target.reply_document(
            document=f,
            filename=tool["filename"],
            caption=caption,
            parse_mode="Markdown",
            reply_markup=back_home_keyboard(),
        )


# ================= COMMAND HANDLERS =================
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_ban_message(update):
        return
    u = ensure_user(update.effective_user)
    await update.message.reply_text(
        build_home_text(u),
        parse_mode="Markdown",
        reply_markup=main_menu_keyboard(),
    )


async def balance_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_ban_message(update):
        return
    u = ensure_user(update.effective_user)
    msg = (
        "💰 *YOUR WALLET*\n\n"
        f"🪙 Coins: *{u['coins']:,}*\n\n"
        f"🎮 Games played: {u['games_played']}\n"
        f"🏆 Wins: {u['wins']} | 😔 Losses: {u['losses']}"
    )
    await update.message.reply_text(msg, parse_mode="Markdown", reply_markup=back_home_keyboard())


async def deposit_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_ban_message(update):
        return
    u = ensure_user(update.effective_user)
    now = datetime.utcnow()
    if u["last_daily"]:
        last = datetime.fromisoformat(u["last_daily"])
        if now - last < timedelta(hours=24):
            remaining = timedelta(hours=24) - (now - last)
            hours, rem = divmod(int(remaining.total_seconds()), 3600)
            minutes = rem // 60
            await update.message.reply_text(
                f"⏰ Already claimed! Come back in *{hours}h {minutes}m*.",
                parse_mode="Markdown",
                reply_markup=back_home_keyboard(),
            )
            return
    db_exec(
        "UPDATE users SET coins = coins + ?, last_daily = ? WHERE user_id = ?",
        (DAILY_BONUS, now.isoformat(), u["user_id"]),
    )
    await update.message.reply_text(
        f"🎁 *DAILY BONUS CLAIMED!* ✅\n\n💰 +{DAILY_BONUS} coins added!",
        parse_mode="Markdown",
        reply_markup=back_home_keyboard(),
    )


async def leaderboard_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_ban_message(update):
        return
    rows = db_exec(
        "SELECT username, coins FROM users WHERE is_banned = 0 ORDER BY coins DESC LIMIT 10",
        fetchall=True,
    )
    lines = ["🏆 *LEADERBOARD — RICHEST PLAYERS* 🏆\n"]
    for idx, (uname, coins) in enumerate(rows, start=1):
        lines.append(f"{num_emoji(idx)} @{escape_md(uname)} — *{coins:,}* coins")
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown", reply_markup=back_home_keyboard())


async def exchange_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_ban_message(update):
        return
    u = ensure_user(update.effective_user)
    tools = get_folder_tools()
    await update.message.reply_text(
        build_exchange_text(u, tools),
        parse_mode="Markdown",
        reply_markup=exchange_keyboard(tools),
    )


async def claim_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_ban_message(update):
        return
    ensure_user(update.effective_user)
    if not context.args or not context.args[0].isdigit():
        await exchange_cmd(update, context)
        return
    await send_claimed_tool(update.message, update.effective_user.id, int(context.args[0]))


async def bet_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await check_ban_message(update):
        return
    u = ensure_user(update.effective_user)
    args = context.args
    if len(args) < 2 or not args[0].isdigit():
        await update.message.reply_text(
            "Tap a game button below to bet with buttons:",
            reply_markup=main_menu_keyboard(),
        )
        return
    amount = int(args[0])
    action = args[1].lstrip("/").lower()
    guess = int(args[2]) if len(args) >= 3 and args[2].isdigit() else 0
    if amount <= 0 or u["coins"] < amount:
        await update.message.reply_text(
            not_enough_coins_msg(u["coins"], max(amount, 1)),
            parse_mode="Markdown",
            reply_markup=main_menu_keyboard(),
        )
        return
    if action == "spin" and amount < 5:
        await update.message.reply_text("⚠️ Minimum bet for slots is *5 coins*.", parse_mode="Markdown")
        return
    game_map = {"dice": "dice", "heads": "coinflip", "tails": "coinflip", "red": "roulette", "black": "roulette", "green": "roulette", "spin": "slots", "high": "highlow", "low": "highlow", "equal": "highlow"}
    game = game_map.get(action, "dice")
    result_text, _ = run_bet_logic(u, action, amount, guess)
    await update.message.reply_text(
        result_text,
        parse_mode="Markdown",
        reply_markup=bet_selector_keyboard(game, amount),
    )


# ================= CALLBACK BUTTON HANDLER =================
async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if await check_ban_query(query):
        return
    await query.answer()

    u = ensure_user(query.from_user)
    data = query.data or ""
    parts = data.split(":")
    kind = parts[0]

    if kind == "menu":
        target = parts[1]
        if target == "home":
            context.user_data.pop("awaiting_custom_bet", None)
            await query.edit_message_text(
                build_home_text(u),
                parse_mode="Markdown",
                reply_markup=main_menu_keyboard(),
            )
        elif target == "exchange":
            tools = get_folder_tools()
            await query.edit_message_text(
                build_exchange_text(u, tools),
                parse_mode="Markdown",
                reply_markup=exchange_keyboard(tools),
            )
        else:
            bet = context.user_data.get(f"bet_{target}", 10)
            await query.edit_message_text(
                build_game_text(target, u, bet),
                parse_mode="Markdown",
                reply_markup=bet_selector_keyboard(target, bet),
            )

    elif kind == "setbet":
        _, game, amount_str = parts
        bet = int(amount_str)
        context.user_data[f"bet_{game}"] = bet
        await query.edit_message_text(
            build_game_text(game, u, bet),
            parse_mode="Markdown",
            reply_markup=bet_selector_keyboard(game, bet),
        )

    elif kind == "custombet":
        _, game = parts
        context.user_data["awaiting_custom_bet"] = game
        await query.message.reply_text(
            f"✏️ Send the coin amount you want to bet on *{game}*:",
            parse_mode="Markdown",
        )

    elif kind == "play":
        _, action, amount_str, guess_str = parts
        amount = int(amount_str)
        guess = int(guess_str)
        game_map = {"dice": "dice", "heads": "coinflip", "tails": "coinflip", "red": "roulette", "black": "roulette", "green": "roulette", "spin": "slots", "high": "highlow", "low": "highlow", "equal": "highlow"}
        game = game_map[action]

        if u["coins"] < amount:
            await query.edit_message_text(
                not_enough_coins_msg(u["coins"], amount),
                parse_mode="Markdown",
                reply_markup=bet_selector_keyboard(game, amount),
            )
            return
        if action == "spin" and amount < 5:
            await query.answer("⚠️ Minimum bet for slots is 5 coins.", show_alert=True)
            return

        result_text, _ = run_bet_logic(u, action, amount, guess)
        await query.edit_message_text(
            result_text,
            parse_mode="Markdown",
            reply_markup=bet_selector_keyboard(game, amount),
        )

    elif kind == "claim":
        tool_num = int(parts[1])
        await send_claimed_tool(query.message, query.from_user.id, tool_num)

    elif kind == "action":
        act = parts[1]
        if act == "balance":
            msg = (
                "💰 *YOUR WALLET*\n\n"
                f"🪙 Coins: *{u['coins']:,}*\n"
                f"🎮 Games played: {u['games_played']}\n"
                f"🏆 Wins: {u['wins']} | 😔 Losses: {u['losses']}"
            )
            await query.edit_message_text(msg, parse_mode="Markdown", reply_markup=back_home_keyboard())
        elif act == "leaderboard":
            rows = db_exec(
                "SELECT username, coins FROM users WHERE is_banned = 0 ORDER BY coins DESC LIMIT 10",
                fetchall=True,
            )
            lines = ["🏆 *LEADERBOARD — RICHEST PLAYERS* 🏆\n"]
            for idx, (uname, coins) in enumerate(rows, start=1):
                lines.append(f"{num_emoji(idx)} @{escape_md(uname)} — *{coins:,}* coins")
            await query.edit_message_text("\n".join(lines), parse_mode="Markdown", reply_markup=back_home_keyboard())
        elif act == "reminder":
            msg = (
                "⚠️ *FRIENDLY REMINDER*\n\n"
                "• Entertainment ONLY — NO real money value\n"
                "• Play responsibly • 18+ only ✌️"
            )
            await query.edit_message_text(msg, parse_mode="Markdown", reply_markup=back_home_keyboard())
        elif act == "deposit":
            now = datetime.utcnow()
            if u["last_daily"]:
                last = datetime.fromisoformat(u["last_daily"])
                if now - last < timedelta(hours=24):
                    rem = timedelta(hours=24) - (now - last)
                    h, m = divmod(int(rem.total_seconds()), 3600)
                    await query.edit_message_text(
                        f"⏰ Already claimed! Come back in *{h}h {m // 60}m*.",
                        parse_mode="Markdown",
                        reply_markup=back_home_keyboard(),
                    )
                    return
            db_exec(
                "UPDATE users SET coins = coins + ?, last_daily = ? WHERE user_id = ?",
                (DAILY_BONUS, now.isoformat(), u["user_id"]),
            )
            await query.edit_message_text(
                f"🎁 *DAILY BONUS CLAIMED!* ✅\n\n💰 +{DAILY_BONUS} coins added!",
                parse_mode="Markdown",
                reply_markup=back_home_keyboard(),
            )


async def custom_bet_text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    game = context.user_data.get("awaiting_custom_bet")
    if not game:
        return
    text = (update.message.text or "").strip()
    if not text.isdigit() or int(text) <= 0:
        await update.message.reply_text("Please enter a valid positive number (e.g. `250`).", parse_mode="Markdown")
        return
    amount = int(text)
    context.user_data.pop("awaiting_custom_bet", None)
    context.user_data[f"bet_{game}"] = amount
    u = ensure_user(update.effective_user)
    await update.message.reply_text(
        build_game_text(game, u, amount),
        parse_mode="Markdown",
        reply_markup=bet_selector_keyboard(game, amount),
    )


# ================= ADMIN COMMANDS =================
async def setprice_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if len(context.args) < 2 or not context.args[0].isdigit() or not context.args[1].isdigit():
        await update.message.reply_text("Usage: `/setprice [tool_number] [new_price]`", parse_mode="Markdown")
        return
    tool_num, new_price = int(context.args[0]), int(context.args[1])
    tools = get_folder_tools()
    if tool_num < 1 or tool_num > len(tools):
        await update.message.reply_text("❌ Invalid tool number.")
        return
    tool = tools[tool_num - 1]
    db_exec("UPDATE tool_meta SET price = ? WHERE filename = ?", (new_price, tool["filename"]))
    await update.message.reply_text(f"✅ Updated *{escape_md(tool['name'])}* price to *{new_price:,}* coins.", parse_mode="Markdown")


async def settoolinfo_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    raw = " ".join(context.args)
    parts = [p.strip() for p in raw.split("|")]
    if len(parts) < 3 or not parts[0].isdigit():
        await update.message.reply_text("Usage: `/settoolinfo [tool_number] | [Name] | [Description]`", parse_mode="Markdown")
        return
    tool_num = int(parts[0])
    tools = get_folder_tools()
    if tool_num < 1 or tool_num > len(tools):
        await update.message.reply_text("❌ Invalid tool number.")
        return
    tool = tools[tool_num - 1]
    new_name, new_desc = parts[1], " | ".join(parts[2:])
    db_exec("UPDATE tool_meta SET name = ?, description = ? WHERE filename = ?", (new_name, new_desc, tool["filename"]))
    await update.message.reply_text(f"✅ Updated tool #{tool_num} to *{escape_md(new_name)}*.", parse_mode="Markdown")


async def removetool_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Usage: `/removetool [tool_number]`", parse_mode="Markdown")
        return
    tool_num = int(context.args[0])
    tools = get_folder_tools()
    if tool_num < 1 or tool_num > len(tools):
        await update.message.reply_text("❌ Invalid tool number.")
        return
    tool = tools[tool_num - 1]
    if os.path.isfile(tool["filepath"]):
        os.remove(tool["filepath"])
    db_exec("DELETE FROM tool_meta WHERE filename = ?", (tool["filename"],))
    await update.message.reply_text(f"🗑️ Removed *{escape_md(tool['name'])}*.", parse_mode="Markdown")


async def listtools_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    tools = get_folder_tools()
    if not tools:
        await update.message.reply_text(f"No .py tools in `{TOOLS_DIR}/`.", parse_mode="Markdown")
        return
    lines = [f"{num_emoji(i)} {escape_md(t['name'])} (`{escape_md(t['filename'])}`) — {t['price']:,} coins" for i, t in enumerate(tools, 1)]
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def givecoins_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if len(context.args) < 2 or not context.args[1].isdigit():
        await update.message.reply_text("Usage: `/givecoins [@username or user_id] [amount]`", parse_mode="Markdown")
        return
    target = resolve_target_user(context.args[0])
    if not target:
        await update.message.reply_text("❌ User not found.")
        return
    amount = int(context.args[1])
    db_exec("UPDATE users SET coins = coins + ? WHERE user_id = ?", (amount, target[0]))
    await update.message.reply_text(f"✅ Gave *{amount:,}* coins to @{escape_md(target[1])}.", parse_mode="Markdown")


async def takecoins_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if len(context.args) < 2 or not context.args[1].isdigit():
        await update.message.reply_text("Usage: `/takecoins [@username or user_id] [amount]`", parse_mode="Markdown")
        return
    target = resolve_target_user(context.args[0])
    if not target:
        await update.message.reply_text("❌ User not found.")
        return
    amount = int(context.args[1])
    new_coins = max(0, target[2] - amount)
    db_exec("UPDATE users SET coins = ? WHERE user_id = ?", (new_coins, target[0]))
    await update.message.reply_text(f"✅ Took *{amount:,}* coins from @{escape_md(target[1])}. New balance: {new_coins:,}.", parse_mode="Markdown")


async def ban_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Usage: `/ban [@username or user_id] [reason]`", parse_mode="Markdown")
        return
    target = resolve_target_user(context.args[0])
    if not target:
        await update.message.reply_text("❌ User not found.")
        return
    reason = " ".join(context.args[1:]) or "No reason provided"
    db_exec("UPDATE users SET is_banned = 1, ban_reason = ? WHERE user_id = ?", (reason, target[0]))
    await update.message.reply_text(f"🚫 Banned @{target[1]}.\nReason: {reason}")


async def unban_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Usage: `/unban [@username or user_id]`", parse_mode="Markdown")
        return
    target = resolve_target_user(context.args[0])
    if not target:
        await update.message.reply_text("❌ User not found.")
        return
    db_exec("UPDATE users SET is_banned = 0, ban_reason = NULL WHERE user_id = ?", (target[0],))
    await update.message.reply_text(f"✅ Unbanned @{target[1]}.")


async def coins_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("Usage: `/coins [@username or user_id]`", parse_mode="Markdown")
        return
    target = resolve_target_user(context.args[0])
    if not target:
        await update.message.reply_text("❌ User not found.")
        return
    await update.message.reply_text(f"💰 @{escape_md(target[1])} has *{target[2]:,}* coins.", parse_mode="Markdown")


# ================= MAIN =================
def main():
    init_db()
    app = Application.builder().token(BOT_TOKEN).build()

    # Commands
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("balance", balance_cmd))
    app.add_handler(CommandHandler("deposit", deposit_cmd))
    app.add_handler(CommandHandler("leaderboard", leaderboard_cmd))
    app.add_handler(CommandHandler(["exchange", "shop"], exchange_cmd))
    app.add_handler(CommandHandler("claim", claim_cmd))
    app.add_handler(CommandHandler("bet", bet_cmd))

    # Admin
    app.add_handler(CommandHandler("setprice", setprice_cmd))
    app.add_handler(CommandHandler("settoolinfo", settoolinfo_cmd))
    app.add_handler(CommandHandler("removetool", removetool_cmd))
    app.add_handler(CommandHandler("listtools", listtools_cmd))
    app.add_handler(CommandHandler("givecoins", givecoins_cmd))
    app.add_handler(CommandHandler("takecoins", takecoins_cmd))
    app.add_handler(CommandHandler("ban", ban_cmd))
    app.add_handler(CommandHandler("unban", unban_cmd))
    app.add_handler(CommandHandler("coins", coins_cmd))

    # Buttons & custom bet text
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, custom_bet_text_handler))

    print("🎰 Lucky King Casino (Buttons) bot is running...")
    app.run_polling()


if __name__ == "__main__":
    main()
