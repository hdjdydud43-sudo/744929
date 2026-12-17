"""
ᎬɢᴏɪꜱᴛɪᏟ 𝙽ᴜᴍ 𝚂ᴛᴏʀᴇ !! — Main Bot
Owner: @TheLordEgo (8973653244)
Stack: python-telegram-bot v20, Motor (MongoDB Atlas), TGMandi API
"""

import asyncio, functools, logging, random, math, time, unicodedata
from telegram import Update, InlineKeyboardButton as _PTBInlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, ContextTypes, filters,
)
from telegram.constants import ParseMode

# Styled button theme adapted from the requested reference bot.
_CUSTOM_BUTTON_ICONS = {
    "browse": "5445326466067754897",
    "wallet": "5769126056262898415",
    "orders": "5445104308884370368",
    "profile": "6035084557378654059",
    "sales": "5445203741672243391",
    "support": "5444931419270839381",
    "terms": "5258474669769497337",
    "back": "5447506720316225765",
}
def _plain_button_label(value):
    value = "".join(ch for ch in str(value or "") if ch not in "\ufe0e\ufe0f\u200d").lstrip()
    while value and unicodedata.category(value[0])[0] in ("S", "P"):
        value = value[1:].lstrip()
    return value.strip()
def StyledInlineKeyboardButton(text, *args, **kwargs):
    label = _plain_button_label(text).casefold()
    style, icon = "primary", None
    if "terms" in label or label.startswith("tos"):
        style, icon = "danger", _CUSTOM_BUTTON_ICONS["terms"]
    elif any(word in label for word in ("cancel", "decline", "remove", "delete", "close", "end bot session")):
        style = "danger"
    elif "back" in label:
        style, icon = "success", _CUSTOM_BUTTON_ICONS["back"]
    elif "browse" in label:
        style, icon = "success", _CUSTOM_BUTTON_ICONS["browse"]
    elif "wallet" in label:
        icon = _CUSTOM_BUTTON_ICONS["wallet"]
    elif "orders" in label:
        icon = _CUSTOM_BUTTON_ICONS["orders"]
    elif "profile" in label:
        icon = _CUSTOM_BUTTON_ICONS["profile"]
    elif "sales" in label:
        icon = _CUSTOM_BUTTON_ICONS["sales"]
    elif "support" in label:
        icon = _CUSTOM_BUTTON_ICONS["support"]
    elif any(word in label for word in ("buy", "confirm", "accept", "continue", "verify", "add account", "add balance", "add funds")):
        style = "success"
    api_kwargs = dict(kwargs.pop("api_kwargs", {}) or {})
    api_kwargs["style"] = style
    if icon:
        api_kwargs["icon_custom_emoji_id"] = icon
        text = _plain_button_label(text)
        if icon in (_CUSTOM_BUTTON_ICONS["sales"], _CUSTOM_BUTTON_ICONS["support"]):
            for suffix in (" ↗", " ↘"):
                if text.endswith(suffix): text = text[:-len(suffix)].rstrip()
    kwargs["api_kwargs"] = api_kwargs
    return _PTBInlineKeyboardButton(text, *args, **kwargs)

from config import load_config, save_config
from database import Database
from tgmandi_api import TGMandiAPI

logging.basicConfig(format="%(asctime)s | %(name)s | %(levelname)s | %(message)s", level=logging.INFO)
logger = logging.getLogger(__name__)

captcha_state: dict[int, dict] = {}
# Cache country list per server to avoid hammering API
country_cache: dict[int, list] = {}
# Server 2 only: serialize refreshes and avoid repeated calls after upstream throttling.
country_fetch_locks: dict[int, asyncio.Lock] = {}
country_cache_ts: dict[int, float] = {}
COUNTRY_CACHE_TTL = 600  # seconds
rate_limit_until: dict[int, float] = {}

# ══════════════════════════════════════════════════════════════════════════════
#  HELPERS
# ══════════════════════════════════════════════════════════════════════════════

def gen_captcha() -> dict:
    a = random.randint(10, 70); b = random.randint(10, 70); ans = a + b
    wrongs: set[int] = set()
    while len(wrongs) < 3:
        w = ans + random.choice([-1, 1]) * random.randint(2, 25)
        if w > 0 and w != ans: wrongs.add(w)
    choices = list(wrongs) + [ans]; random.shuffle(choices)
    return {"q": f"{a} + {b}", "answer": ans, "choices": choices}

async def check_force_join(bot, user_id: int, channels: list) -> list[str]:
    if not channels:
        return []
    missing = []
    for ch in channels:
        try:
            m = await bot.get_chat_member(ch["username"], user_id)
            if m.status in ("left", "kicked"): missing.append(ch["name"])
        except Exception as exc:
            logger.warning("force-join check failed for %s: %s (is the bot admin there?)", ch.get("username"), exc)
            missing.append(ch["name"])
    return missing

def esc(text: str) -> str:
    for ch in r"\_*[]()~`>#+-=|{}.!":
        text = str(text).replace(ch, f"\\{ch}")
    return text

def ep(amount: float) -> str:
    """Escape a price/float for MarkdownV2 — dots must be escaped."""
    return esc(f"{amount:.2f}")

# ── answer-once helper: Telegram allows ONE answerCallbackQuery per query ─────
_ANSWERED: set = set()

async def qans(q, text=None, show_alert=False):
    if q.id in _ANSWERED:
        return
    _ANSWERED.add(q.id)
    if len(_ANSWERED) > 5000:
        _ANSWERED.clear(); _ANSWERED.add(q.id)
    try:
        await q.answer(text, show_alert=show_alert)
    except Exception:
        pass

def answer_once(fn):
    """Run handler; guarantee exactly one (silent) answer if the handler gave none."""
    @functools.wraps(fn)
    async def wrapper(update, ctx):
        try:
            return await fn(update, ctx)
        finally:
            q = update.callback_query
            if q is not None:
                await qans(q)
    return wrapper

def owner_only(fn):
    @functools.wraps(fn)
    async def wrapper(update, ctx):
        user = update.effective_user
        if not user or user.id != ctx.bot_data["cfg"]["owner_id"]:
            q = update.callback_query
            if q is not None:
                await qans(q, "Not allowed.", show_alert=True)
            return
        return await fn(update, ctx)
    return wrapper

async def notify_owner(ctx, text: str):
    try:
        await ctx.bot.send_message(ctx.bot_data["cfg"]["owner_id"], text)
    except Exception:
        logger.exception("notify_owner failed")

def esc_code(text) -> str:
    """Escape for MarkdownV2 code/pre blocks (only ` and \\ are special there)."""
    return str(text).replace("\\", "\\\\").replace("`", "\\`")

def yn(v) -> str: return "Yes" if v and str(v).lower() not in ("no", "false", "0", "") else "No"

def apply_markup(provider_price: float, markup_key: str, cfg: dict) -> float:
    """Auto Pricing: what WE charge the user for a provider account.
    markup_key is 'server1_markup_pct' | 'server2_markup_pct' | 'manual_markup_pct'."""
    pricing = cfg.get("pricing") or {}
    pct = float(pricing.get(markup_key, 0) or 0)
    min_margin = float(pricing.get("min_margin", 0) or 0)
    pct_price = provider_price * (1 + pct / 100)
    floor_price = provider_price + min_margin
    return round(max(pct_price, floor_price), 2)

# ══════════════════════════════════════════════════════════════════════════════
#  BUILDERS
# ══════════════════════════════════════════════════════════════════════════════

def build_captcha(cap: dict, attempts: int):
    text = (
        " *SECURITY CHECK*\n_Solve the problem to continue:_\n\n"
        f"`{cap['q']} = ?`\n\n┃ _Attempts remaining : {attempts}_"
    )
    btns = []
    row = []
    for c in cap["choices"]:
        row.append(StyledInlineKeyboardButton(str(c), callback_data=f"cap_{c}"))
        if len(row) == 2: btns.append(row); row = []
    if row: btns.append(row)
    return text, InlineKeyboardMarkup(btns)

def build_forcejoin(channels: list):
    text = " *CHANNEL SUBSCRIPTION REQUIRED*\n\nYou must join the following channels to use this bot:\n\n"
    for i, ch in enumerate(channels, 1): text += f"  {i}\\. {esc(ch['name'])}\n"
    text += "\n┃ _After joining all channels, tap the button below to verify\\._"
    btns = [[StyledInlineKeyboardButton(f"Join  {ch['name']} ↗", url=ch["link"])] for ch in channels]
    btns.append([StyledInlineKeyboardButton(" Verify Membership", callback_data="verify_join")])
    return text, InlineKeyboardMarkup(btns)

def build_tos(cfg: dict):
    text = (
        " *TERMS OF SERVICE*\n_PLEASE READ CAREFULLY BEFORE YOU CONTINUE_\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        " *NO REFUNDS*\nAll sales are final\\. No refunds under any circumstances\\.\n\n"
        " *SUB\\-₹14 RULE*\nAccounts priced below ₹14 carry no warranty for login failures or missing codes\\.\n\n"
        " *NO RE\\-LOGINS*\nSessions are permanently closed after purchase\\. One login only\\.\n\n"
        " *NO LONGEVITY GUARANTEE*\nWe do not guarantee account lifespan, 2FA status or spam block status\\.\n\n"
        " *LIABILITY*\nUse at your own risk\\. We are not responsible for loss of funds or accounts\\.\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "┃ _By tapping I Accept you confirm that you have read and agree to all of the above\\._\n\n"
        f"_Developed by {esc(cfg['owner_username'])} · Part of Nobelots and Sync Org_"
    )
    btns = [
        [StyledInlineKeyboardButton(" I Accept and Continue", callback_data="tos_accept")],
        [StyledInlineKeyboardButton(" Decline",               callback_data="tos_decline")],
    ]
    return text, InlineKeyboardMarkup(btns)

def build_tos_declined():
    text = (
        " *TERMS NOT ACCEPTED*\n_YOU CANNOT USE THE BOT YET_\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "┃ _You need to accept the Terms of Service to use this bot\\. You can review them again at any time\\._"
    )
    return text, InlineKeyboardMarkup([[StyledInlineKeyboardButton(" Review Terms", callback_data="tos_review")]])

def build_menu(first_name: str, user_id: int, balance: float, cfg: dict):
    name = first_name or "User"
    text = (
        "𝗡𝗢𝗕𝗘𝗟𝗢𝗧𝗦\nᴘʀᴇᴍɪᴜᴍ ᴛᴇʟᴇɢʀᴀᴍ ᴀᴄᴄᴏᴜɴᴛ ꜱᴛᴏʀᴇ\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"Welcome,  {name}\n\n"
        f"ᴜꜱᴇʀ ɪᴅ  ·  {user_id}\n"
        f"ʙᴀʟᴀɴᴄᴇ  ·  ₹{balance:.2f}\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "Browse and purchase verified Telegram accounts.\n"
        "Instant delivery  ·  Secure checkout  ·  24/7 support"
    )
    btns = [
        [StyledInlineKeyboardButton("Browse Accounts", callback_data="browse")],
        [StyledInlineKeyboardButton("Wallet", callback_data="wallet"),
         StyledInlineKeyboardButton("My Orders", callback_data="orders")],
        [StyledInlineKeyboardButton("Profile", callback_data="profile")],
        [StyledInlineKeyboardButton("Sales", url=cfg["sales_link"]),
         StyledInlineKeyboardButton("Support", url=cfg["support_link"])],
        [StyledInlineKeyboardButton("Terms of Service", callback_data="tos_view")],
    ]
    return text, InlineKeyboardMarkup(btns)

def build_browse(cfg: dict):
    text = (
        "𝗡𝗢𝗕𝗘𝗟𝗢𝗧𝗦\nꜱᴇʟᴇᴄᴛ ᴀ ꜱᴇʀᴠɪᴄᴇ\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "Choose the type of account you want to buy."
    )
    btns = [
        [StyledInlineKeyboardButton("Telegram", callback_data="service_telegram")],
        [StyledInlineKeyboardButton("WhatsApp", callback_data="service_whatsapp")],
        [StyledInlineKeyboardButton("back", callback_data="menu")],
    ]
    return text, InlineKeyboardMarkup(btns)

def build_server_select(cfg: dict):
    text = (
        "𝗡𝗢𝗕𝗘𝗟𝗢𝗧𝗦\nꜱᴇʟᴇᴄᴛ ᴀ ꜱᴇʀᴠᴇʀ\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "Choose a server below to browse the available stock, check live prices and buy accounts instantly."
    )
    btns = [
        [StyledInlineKeyboardButton("Server 1  ·  Cheap Accounts", callback_data="srv_1")],
        [StyledInlineKeyboardButton("Server 2  ·  Good Quality", callback_data="srv_2")],
        [StyledInlineKeyboardButton("Server 3  ·  Manually Added", callback_data="srv_3")],
        [StyledInlineKeyboardButton("back", callback_data="browse")],
    ]
    return text, InlineKeyboardMarkup(btns)

def build_server1_terms():
    text = (
        "𝗦𝗘𝗥𝗩𝗘𝗥 𝟭  ·  𝗖𝗛𝗘𝗔𝗣 𝗔𝗖𝗖𝗢𝗨𝗡𝗧𝗦\nᴛᴇʀᴍs ᴀɴᴅ ᴄᴏɴᴅɪᴛɪᴏɴs\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "𝗢𝗥𝗜𝗚𝗜𝗡\nAccounts in this section come from these origins:\n"
        "Phishing  ·  Stealer  ·  Resale  ·  Brute\n\n"
        "𝗥𝗜𝗦𝗞\nThese are high risk accounts. Please understand before you buy:\n"
        "1.  The account can get logged out at any time.\n"
        "2.  The OTP / login code may not arrive on some accounts.\n"
        "3.  The account can get frozen, limited or banned.\n\n"
        "𝗡𝗢 𝗥𝗘𝗙𝗨𝗡𝗗\nNo refund will be issued on Server 1 accounts under any circumstances. "
        "This applies whether the OTP arrives or not, and whether the account logs out, freezes, gets limited or banned, or anything else happens after purchase.\n\n"
        "━━━━━━━━━━━━━━━━━━━━\nBy tapping I Agree you confirm that you have read and accepted all of the above."
    )
    return text, InlineKeyboardMarkup([
        [StyledInlineKeyboardButton("I Agree and Continue", callback_data="srv1_agree")],
        [StyledInlineKeyboardButton("Decline", callback_data="service_telegram")],
    ])

def build_country_list(countries: list, page: int, server: int, balance: float, cfg: dict, sort_mode: str = "price_asc", search_query: str = ""):
    per_page    = 22
    total_pages = max(1, math.ceil(len(countries) / per_page))
    page        = max(0, min(page, total_pages - 1))
    slice_      = countries[page * per_page: (page + 1) * per_page]
    total_acc   = sum(c.get("stock", 0) for c in countries)

    if server == 2:
        text = (
            "𝗡𝗢𝗕𝗘𝗟𝗢𝗧𝗦\nᴄʟɪᴄᴋ ᴄᴏᴜɴᴛʀʏ ᴛᴏ ᴠɪᴇᴡ ᴘʀɪᴄᴇ ᴀɴᴅ ꜱᴛᴏᴄᴋ\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"Balance:  ₹{esc(f'{balance:.2f}')}\n"
            f"Accounts: {esc(f'{total_acc:,}')}  \\|  Countries: {len(countries)}\n"
            f"Page:     {page+1} of {total_pages}\n"
            "━━━━━━━━━━━━━━━━━━━━"
        )
    else:
        text = (
            "𝗡𝗢𝗕𝗘𝗟𝗢𝗧𝗦\nᴄʟɪᴄᴋ ᴄᴏᴜɴᴛʀʏ ᴛᴏ ᴠɪᴇᴡ ᴘʀɪᴄᴇ ᴀɴᴅ ꜱᴛᴏᴄᴋ\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            f"Balance:  ₹{esc(f'{balance:.2f}')}\n"
            f"Accounts: {esc(f'{total_acc:,}')}  \\|  Countries: {len(countries)}\n"
            f"Page:     {page+1} of {total_pages}\n"
            "━━━━━━━━━━━━━━━━━━━━"
        )
    btns = []
    row = []
    for c in slice_:
        mk = apply_markup(c['min_price'], "server1_markup_pct" if server == 1 else "server2_markup_pct", cfg) if c['min_price'] else 0
        price_str = f"₹{mk:.2f}" if mk else "—"
        label = f"{c['flag']} {c['code']} ¦ {price_str}"
        row.append(StyledInlineKeyboardButton(label, callback_data=f"country_{server}_{c['code']}_0"))
        if len(row) == 2: btns.append(row); row = []
    if row: btns.append(row)

    nav = []
    start_p = max(0, page - 3); end_p = min(total_pages, start_p + 7)
    for p in range(start_p, end_p):
        page_label = f"[{p+1}]" if p == page else str(p+1)
        page_data = f"clist_{server}_{p}"
        if server == 2:
            page_button = _PTBInlineKeyboardButton(page_label, callback_data=page_data,
                                                  api_kwargs={"style": "danger"})
        else:
            page_button = StyledInlineKeyboardButton(page_label, callback_data=page_data)
        nav.append(page_button)
    if nav: btns.append(nav)
    back_button = StyledInlineKeyboardButton("back", callback_data="service_telegram")
    if server == 2:
        sort_labels = {"name_asc": "A → Z", "price_desc": "Price · High to Low", "price_asc": "Price · Low to High"}
        sort_label = sort_labels.get(sort_mode, sort_labels["price_asc"])
        search_button = _PTBInlineKeyboardButton(
            "Search", callback_data=f"csearch_{server}_{page}",
            api_kwargs={"style": "success", "icon_custom_emoji_id": "5444989577422993015"})
        filter_button = _PTBInlineKeyboardButton(
            "Filters", callback_data=f"cfilter_{server}_{page}",
            api_kwargs={"style": "success", "icon_custom_emoji_id": "5445408306669582934"})
        sort_button = _PTBInlineKeyboardButton(
            f"Sort  ·  {sort_label}", callback_data=f"csort_{server}_{page}",
            api_kwargs={"style": "success", "icon_custom_emoji_id": "5445088739627924307"})
    else:
        search_button = StyledInlineKeyboardButton("Search", callback_data=f"csearch_{server}")
        filter_button = StyledInlineKeyboardButton("Filters", callback_data=f"cfilter_{server}")
        sort_button = StyledInlineKeyboardButton("Sort · Price · Low to High", callback_data=f"csort_{server}")
    btns.append([back_button, search_button, filter_button])
    btns.append([sort_button])
    return text, InlineKeyboardMarkup(btns)


S2_FILTER_DEFAULTS = {
    "spam": "Spam Free",
    "premium": "Any",
    "origin": "",
    "email": "Required",
    "keyword": "",
}


def s2_filter_state(user_data: dict) -> dict:
    state = user_data.get("s2_filters")
    if not isinstance(state, dict):
        state = dict(S2_FILTER_DEFAULTS)
        user_data["s2_filters"] = state
    for key, value in S2_FILTER_DEFAULTS.items():
        state.setdefault(key, value)
    return state


def s2_filters_active(user_data: dict) -> bool:
    state = s2_filter_state(user_data)
    return any(state.get(key) != value for key, value in S2_FILTER_DEFAULTS.items())


def s2_country_view(countries: list, user_data: dict) -> list:
    """Return a per-user filtered/sorted copy; never mutate the shared API cache."""
    items = [dict(country) for country in (countries or [])]
    query = str(user_data.get("s2_country_query", "")).strip().casefold()
    if query:
        matched = []
        for country in items:
            searchable = " ".join(str(country.get(key, "")) for key in (
                "name", "code", "iso2", "calling_code", "dial_code", "phone_code"
            )).casefold()
            if query in searchable:
                matched.append(country)
        items = matched
    mode = user_data.get("s2_sort_mode", "price_asc")
    if mode == "name_asc":
        items.sort(key=lambda country: str(country.get("name") or country.get("code") or "").casefold())
    elif mode == "price_desc":
        items.sort(key=lambda country: float(country.get("min_price") or 0), reverse=True)
    else:
        items.sort(key=lambda country: float(country.get("min_price") or 0))
    return items


def build_server2_country_page(countries: list, page: int, balance: float, user_data: dict, cfg: dict):
    view = s2_country_view(countries, user_data)
    mode = user_data.get("s2_sort_mode", "price_asc")
    query = str(user_data.get("s2_country_query", "")).strip()
    text, markup = build_country_list(view, page, 2, balance, cfg, mode, query)
    if query and not view:
        text = "🔎 *No country matched this search*\n\n" + text
    return text, markup


def s2_account_filter_menu(user_data: dict):
    state = s2_filter_state(user_data)
    origin = state.get("origin") or "Any"
    keyword = state.get("keyword") or "—"
    text = (
        "Filters  Active\n\n"
        f"Spam      : {esc(state.get('spam', 'Spam Free'))}\n"
        f"Premium   : {esc(state.get('premium', 'Any'))}\n"
        f"Origin    : {esc(origin)}\n"
        f"Email     : {esc(state.get('email', 'Required'))}\n"
        f"Search    : {esc(keyword)}\n\n"
        "Tap a filter to change it. Filters apply instantly when browsing\\."
    )
    buttons = [
        [StyledInlineKeyboardButton("Spam", callback_data="s2_filter_spam"),
         StyledInlineKeyboardButton("Premium", callback_data="s2_filter_premium")],
        [StyledInlineKeyboardButton("Origin", callback_data="s2_filter_origin"),
         StyledInlineKeyboardButton("Email", callback_data="s2_filter_email")],
        [StyledInlineKeyboardButton("Search Keyword", callback_data="s2_filter_keyword")],
        [StyledInlineKeyboardButton("Reset Filters", callback_data="s2_filter_reset")],
        [StyledInlineKeyboardButton("Back", callback_data="s2_filter_back")],
    ]
    return text, InlineKeyboardMarkup(buttons)

def s2_sort_menu(user_data: dict):
    mode = user_data.get("s2_sort_mode", "price_asc")
    options = [
        ("name_asc", "A  →  Z", "s2_sort_name"),
        ("price_asc", "Price  ·  Low to High", "s2_sort_price_asc"),
        ("price_desc", "Price  ·  High to Low", "s2_sort_price_desc"),
    ]
    rows = []
    for key, label, callback in options:
        if key == mode: label += "  ·  active"
        rows.append([StyledInlineKeyboardButton(label, callback_data=callback)])
    rows.append([StyledInlineKeyboardButton("Back", callback_data="s2_sort_back")])
    return "𝗦𝗢𝗥𝗧 𝗖𝗢𝗨𝗡𝗧𝗥𝗜𝗘𝗦\n\nChoose how to order the country list:", InlineKeyboardMarkup(rows)

def s2_truth_value(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if value is None:
        return None
    text = str(value).strip().casefold()
    if text in {"1", "true", "yes", "y", "on", "premium", "has premium"}:
        return True
    if text in {"0", "false", "no", "n", "off", "none", "null", "not checked", "unknown", "—", "-", ""}:
        return False if text in {"0", "false", "no", "n", "off", "none", "null", ""} else None
    if text.startswith("no ") or text in {"free", "standard", "basic", "non-premium"}:
        return False
    return None


def s2_is_spam_free(account: dict) -> bool:
    if "spam_free" in account:
        explicit = s2_truth_value(account.get("spam_free"))
        if explicit is not None:
            return explicit
    value = account.get("spam")
    if isinstance(value, bool):
        return not value
    text = str(value or "").strip().casefold()
    if text in {"0", "false", "no", "clean", "safe", "clear", "passed", "verified", "spam free", "spam-free", "not spam", "no spam"}:
        return True
    if any(term in text for term in ("spam", "flagged", "reported", "abuse")) and not any(term in text for term in ("not spam", "spam free", "spam-free", "no spam")):
        return False
    return False


def apply_s2_account_filters(data: dict, user_data: dict) -> dict:
    state = s2_filter_state(user_data)
    result = dict(data or {})
    source = list(result.get("accounts") or [])
    filtered = []
    keyword = str(state.get("keyword") or "").strip().casefold()
    origin = str(state.get("origin") or "").strip().casefold()
    for account in source:
        if state.get("spam") == "Spam Free" and not s2_is_spam_free(account):
            continue
        premium = s2_truth_value(account.get("premium"))
        if state.get("premium") == "Premium Only" and premium is not True:
            continue
        if state.get("premium") == "Non-Premium" and premium is not False:
            continue
        if state.get("email") in {"Has Email", "Required"}:
            email = account.get("email")
            has_email = bool(email) and str(email).strip().casefold() not in {"false", "no", "0", "none", "null"}
            if not has_email:
                continue
        elif state.get("email") == "No Email":
            email = account.get("email")
            has_email = bool(email) and str(email).strip().casefold() not in {"false", "no", "0", "none", "null"}
            if has_email:
                continue
        if origin:
            value = " ".join(str(account.get(key, "")) for key in ("origin_label", "origin")).casefold()
            if origin not in value:
                continue
        if keyword:
            searchable = " ".join(str(account.get(key, "")) for key in (
                "id", "country", "country_name", "origin_label", "origin", "spam", "premium", "dc", "channels", "chats"
            )).casefold()
            if keyword not in searchable:
                continue
        filtered.append(account)
    result["accounts"] = filtered
    result["s2_filters_active"] = s2_filters_active(user_data)
    result["s2_matches_on_page"] = len(filtered)
    return result


async def edit_s2_country_page(q, ctx, page: int):
    db: Database = ctx.bot_data["db"]
    user = await db.get_user(q.from_user.id)
    countries = country_cache.get(2, [])
    ctx.user_data["s2_country_page"] = page
    text, markup = build_server2_country_page(countries, page, user["balance"], ctx.user_data, ctx.bot_data["cfg"])
    await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN)


async def edit_s2_account_page(q, ctx, country_code: str, page: int):
    cached = ctx.user_data.get("s2_last_account_page")
    api: TGMandiAPI = ctx.bot_data["api"]
    if not cached or cached.get("country") != country_code or cached.get("page") != page:
        countries = country_cache.get(2, [])
        country = next((item for item in countries if item.get("code") == country_code), {})
        raw = await api.get_accounts(country_code, page=page + 1)
        cached = {"country": country_code, "page": page, "flag": country.get("flag", ""), "data": raw}
        ctx.user_data["s2_last_account_page"] = cached
    visible = apply_s2_account_filters(cached["data"], ctx.user_data)
    text, markup = build_account_list(visible, country_code, cached.get("flag", ""), page, 2, ctx.bot_data["cfg"])
    await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN)


async def handle_s2_text_input(update: Update, ctx: ContextTypes.DEFAULT_TYPE, text: str, input_state: dict):
    user = update.effective_user
    chat = update.effective_chat
    kind = input_state.get("kind")
    value = str(text or "").strip()[:64]
    try:
        await update.message.delete()
    except Exception:
        pass
    ctx.user_data.pop("s2_input", None)
    if kind == "country_search":
        ctx.user_data["s2_country_query"] = "" if value.casefold() in {"clear", "reset", "*"} else value
        ctx.user_data["s2_country_page"] = 0
        db: Database = ctx.bot_data["db"]
        account = await db.get_user(user.id)
        content, markup = build_server2_country_page(country_cache.get(2, []), 0, account["balance"], ctx.user_data, ctx.bot_data["cfg"])
        await ctx.bot.send_message(chat.id, content, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)
        return
    filters = s2_filter_state(ctx.user_data)
    cleaned = "" if value.casefold() in {"clear", "reset", "any", "*"} else value[:48]
    if kind == "filter_origin":
        filters["origin"] = cleaned
    elif kind == "filter_keyword":
        filters["keyword"] = cleaned
    content, markup = s2_account_filter_menu(ctx.user_data)
    await ctx.bot.send_message(chat.id, content, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)

def build_account_list(data: dict, country_code: str, flag: str,
                        page: int, server: int, cfg: dict):
    accounts    = data["accounts"]
    total_stock = data["total_stock"]
    markup_key  = "server1_markup_pct" if server == 1 else "server2_markup_pct"
    min_price   = apply_markup(accounts[0]["price"], markup_key, cfg) if accounts else 0
    # pages are API-side, 20 per page approx
    per_page    = 16
    total_pages = max(1, math.ceil(total_stock / per_page))

    country_name = accounts[0].get("country_name", country_code) if accounts else country_code
    text = (
        f"{flag} *{esc(country_name.upper())}*\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"┃ Stock : {esc(f'{total_stock:,}')}\n"
        f"┃ From  : ₹{esc(f'{min_price:.2f}')}\n"
        f"┃ Page  : {page+1} of {total_pages}"
    )
    if server == 2 and data.get("s2_filters_active"):
        text += f"\n\n🔎 *Matches on this API page:* {len(accounts)}"
        if not accounts:
            text += "\n No matches on this page. Use page buttons or adjust filters."
    btns = []
    row = []
    for acc in accounts:
        label = f"{flag} {country_code} ¦ ₹{apply_markup(acc['price'], markup_key, cfg):.2f}"
        row.append(StyledInlineKeyboardButton(label,
            callback_data=f"acc_{server}_{acc['id']}_{country_code}_{page}"))
        if len(row) == 2: btns.append(row); row = []
    if row: btns.append(row)

    nav = []
    start_p = max(0, page - 3); end_p = min(total_pages, start_p + 7)
    for p in range(start_p, end_p):
        nav.append(StyledInlineKeyboardButton(f"[{p+1}]" if p == page else str(p+1),
                                         callback_data=f"alist_{server}_{country_code}_{p}"))
    if nav: btns.append(nav)
    if not (server == 2 and data.get("s2_filters_active")):
        btns.append([StyledInlineKeyboardButton(" Bulk Buy", callback_data=f"bulk_{server}_{country_code}")])
    back_button = StyledInlineKeyboardButton("back", callback_data=f"srv_{server}")
    if server == 2:
        filter_button = _PTBInlineKeyboardButton(
            "Filters", callback_data=f"afilter_{server}_{country_code}_{page}",
            api_kwargs={"style": "success", "icon_custom_emoji_id": "5445408306669582934"})
    else:
        filter_button = StyledInlineKeyboardButton(
            "Filters", callback_data=f"afilter_{server}_{country_code}")
    btns.append([back_button, filter_button])
    return text, InlineKeyboardMarkup(btns)

def build_account_detail(acc: dict, server: int, country_code: str, page: int, cfg: dict):
    shown_price = apply_markup(acc["price"], "server1_markup_pct" if server == 1 else "server2_markup_pct", cfg)
    text = (
        " *ACCOUNT DETAILS*\n━━━━━━━━━━━━━━━━━━━━\n\n"
        f"Country        : {esc(acc.get('flag',''))} {esc(acc.get('country_name', acc.get('country','')))}\n"
        f"Price            : ₹{ep(shown_price)}\n"
        f"Origin           : {esc(acc.get('origin_label', acc.get('origin','—')))}\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"Uploaded    : {esc(acc.get('uploaded_fmt','Unknown'))}\n"
        f"Last Seen   : {esc(acc.get('last_seen_fmt','Unknown'))}\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"Premium       : {yn(acc.get('premium'))}\n"
        f"Channels       : {acc.get('channels',0)} Ch \\| Chats: {acc.get('chats',0)}\n"
        f"Spam            : {esc(str(acc.get('spam','Not Checked')))}\n"
        f"2FA              : {yn(acc.get('password'))}\n"
        f"Email           : {yn(acc.get('email'))}\n"
        f"DC               : {esc(str(acc.get('dc','—')))}"
    )
    btns = [
        [StyledInlineKeyboardButton(f" Buy  ₹{shown_price:.2f}",
            callback_data=f"buy_{server}_{acc['id']}_{country_code}_{page}")],
        [
            StyledInlineKeyboardButton("Back",    callback_data=f"alist_{server}_{country_code}_{page}"),
            StyledInlineKeyboardButton(" Refresh", callback_data=f"acc_{server}_{acc['id']}_{country_code}_{page}"),
        ],
    ]
    return text, InlineKeyboardMarkup(btns)

def build_insufficient(needed: float, have: float):
    text = (
        " *INSUFFICIENT BALANCE*\n\n"
        f"Insufficient balance\\. Need ₹{ep(needed)}, have ₹{ep(have)}\\.\n\n"
        "┃ _Please top up your wallet to continue\\._"
    )
    btns = [[StyledInlineKeyboardButton(" Wallet", callback_data="wallet"),
             StyledInlineKeyboardButton("Back",   callback_data="browse")]]
    return text, InlineKeyboardMarkup(btns)

def build_order_success(order: dict, new_balance: float):
    o = order
    phone    = esc(o.get("phone", "—"))
    password = esc(o.get("password") or "Not set")
    order_no = esc(o.get("order_no", "—"))
    country  = esc(o.get("country", "—"))
    price    = o.get("price", 0)
    text = (
        " *PURCHASE SUCCESSFUL*\n━━━━━━━━━━━━━━━━━━━━\n\n"
        f"Order No  : `{order_no}`\n"
        f"Country   : {country}\n"
        f"Price      : ₹{ep(price)}\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"📱 Phone    : `{phone}`\n"
        f"🔑 2FA Pass : `{password}`\n\n"
        f"Remaining Balance : ₹{ep(new_balance)}\n\n"
        "_Screenshot this immediately\\._"
    )
    btns = [
        [StyledInlineKeyboardButton(" Get Login Code", callback_data=f"otp_{order_no}")],
        [StyledInlineKeyboardButton(" End Bot Session", callback_data=f"endsession_{order_no}")],
        [StyledInlineKeyboardButton("Menu", callback_data="menu")],
    ]
    return text, InlineKeyboardMarkup(btns)

def build_bulk_success(data: dict):
    text = (
        " *BULK PURCHASE DONE*\n━━━━━━━━━━━━━━━━━━━━\n\n"
        f"Requested  : {data['total_requested']}\n"
        f"Purchased  : {data['total_purchased']}\n"
        f"Total Spent : ₹{ep(data['total_spent'])}\n"
        f"Remaining   : ₹{ep(data['remaining_balance'])}\n\n"
        "Order numbers:\n"
        + "\n".join(f"`{o}`" for o in data.get("order_numbers", []))
    )
    btns = [[StyledInlineKeyboardButton("Menu", callback_data="menu")]]
    return text, InlineKeyboardMarkup(btns)

def build_wallet(balance: float, deposited: float, spent: float):
    text = (
        "𝗪𝗔𝗟𝗟𝗘𝗧\n\n━━━━━━━━━━━━━━━━━━━━\n"
        f"Balance    :  ₹{ep(balance)}\n"
        f"Deposited  :  ₹{ep(deposited)}\n"
        f"Spent      :  ₹{ep(spent)}\n"
        "━━━━━━━━━━━━━━━━━━━━"
    )
    btns = [
        [StyledInlineKeyboardButton("Add Funds", callback_data="add_funds"),
         StyledInlineKeyboardButton("Transactions", callback_data="txns_0")],
        [StyledInlineKeyboardButton("Back", callback_data="menu")],
    ]
    return text, InlineKeyboardMarkup(btns)

def build_add_funds():
    text = "𝗔𝗗𝗗 𝗙𝗨𝗡𝗗𝗦\n\n━━━━━━━━━━━━━━━━━━━━\nSelect a deposit method:\n━━━━━━━━━━━━━━━━━━━━"
    btns = [
        [StyledInlineKeyboardButton("UPI  ·  Manual", callback_data="deposit_manual")],
        [StyledInlineKeyboardButton("Crypto  ·  Automatic", callback_data="pay_crypto")],
        [StyledInlineKeyboardButton("Back", callback_data="wallet")],
    ]
    return text, InlineKeyboardMarkup(btns)

def build_transactions(txns: list, page: int):
    total = len(txns); page = max(0, min(page, total - 1)) if total else 0
    if not txns:
        text = " *TRANSACTIONS*\n\nNo transactions yet\\."
        btns = [[StyledInlineKeyboardButton("1 / 1", callback_data="noop")],
                [StyledInlineKeyboardButton("Back", callback_data="wallet")]]
    else:
        t    = txns[page]
        text = (
            " *TRANSACTIONS*\n\n"
            f"Amount : ₹{ep(t['amount'])}\n"
            f"Type    : {esc(t['type'])}\n"
            f"Note    : {esc(t.get('note') or '—')}\n"
            f"Date    : {esc(t['created_at'])}"
        )
        nav = []
        if page > 0: nav.append(StyledInlineKeyboardButton("", callback_data=f"txns_{page-1}"))
        nav.append(StyledInlineKeyboardButton(f"{page+1} / {total}", callback_data="noop"))
        if page < total - 1: nav.append(StyledInlineKeyboardButton("", callback_data=f"txns_{page+1}"))
        btns = [nav, [StyledInlineKeyboardButton("Back", callback_data="wallet")]]
    return text, InlineKeyboardMarkup(btns)

def build_orders(orders: list):
    if not orders:
        text = "𝗠𝗬 𝗢𝗥𝗗𝗘𝗥𝗦\n\n━━━━━━━━━━━━━━━━━━━━\nNo orders yet\\.\n━━━━━━━━━━━━━━━━━━━━"
    else:
        lines = ["𝗠𝗬 𝗢𝗥𝗗𝗘𝗥𝗦\n\n━━━━━━━━━━━━━━━━━━━━\n"]
        for o in orders[:10]:
            ono = f" `{esc_code(o['order_no'])}`" if o.get("order_no") else ""
            lines.append(f"• {esc(o['item'])} — ₹{ep(o['price'])}{ono} \\| {esc(o['created_at'])}")
        text = "\n".join(lines)
    btns = []
    for o in orders[:10]:
        if o.get("order_no") and len(btns) < 5:
            btns.append([StyledInlineKeyboardButton(f"Get Code  ·  {str(o['order_no'])[-6:]}",
                                                    callback_data=f"otp_{o['order_no']}")])
    btns.append([StyledInlineKeyboardButton("Browse Accounts", callback_data="browse"),
                 StyledInlineKeyboardButton("Back", callback_data="menu")])
    return text, InlineKeyboardMarkup(btns)

def build_profile(u: dict, order_count: int):
    uname = f"@{u['username']}" if u.get("username") else "—"
    text = (
        "𝗣𝗥𝗢𝗙𝗜𝗟𝗘\n\n━━━━━━━━━━━━━━━━━━━━\n"
        f"Name       :  {esc(u['first_name'])}\n"
        f"Username   :  {esc(uname)}\n"
        f"User ID    :  {u['user_id']}\n"
        f"Joined     :  {esc(u['joined_at'])}\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"Balance    :  ₹{ep(u['balance'])}\n"
        f"Orders     :  {order_count}\n"
        "━━━━━━━━━━━━━━━━━━━━"
    )
    return text, InlineKeyboardMarkup([[StyledInlineKeyboardButton("Back", callback_data="menu")]])

def build_server3(accounts: list, cfg: dict):
    if not accounts:
        text = (
            "🖥 *SERVER 3  ·  MANUALLY ADDED*\n_HAND\\-PICKED ACCOUNTS_\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            "┃ _No accounts in stock right now\\. Please check back soon\\._"
        )
        return text, InlineKeyboardMarkup([[StyledInlineKeyboardButton("Back", callback_data="service_telegram")]])
    text = (
        "🖥 *SERVER 3  ·  MANUALLY ADDED*\n_HAND\\-PICKED ACCOUNTS_\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"Stock : {len(accounts)}"
    )
    btns = [[StyledInlineKeyboardButton(f"{acc['flag']} {acc['label']} ¦ ₹{apply_markup(acc['price'], 'manual_markup_pct', cfg):.2f}",
                                   callback_data=f"s3acc_{acc['id']}")] for acc in accounts]
    btns.append([StyledInlineKeyboardButton("Back", callback_data="browse")])
    return text, InlineKeyboardMarkup(btns)

# ══════════════════════════════════════════════════════════════════════════════
#  HANDLERS — USER FLOW
# ══════════════════════════════════════════════════════════════════════════════

async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    cfg = ctx.bot_data["cfg"]; db: Database = ctx.bot_data["db"]
    user = update.effective_user; chat_id = update.effective_chat.id
    try: await update.message.delete()
    except Exception: pass
    await db.upsert_user(user.id, user.username, user.first_name)
    u = await db.get_user(user.id)
    text, markup = build_menu(user.first_name or "User", user.id, (u or {}).get("balance", 0), cfg)
    msg = await ctx.bot.send_message(chat_id, text, reply_markup=markup)
    ctx.user_data["main_msg"] = msg.message_id

async def cb_captcha(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    cfg = ctx.bot_data["cfg"]; user = update.effective_user
    chosen = int(q.data.split("_")[1]); state = captcha_state.get(user.id)
    if not state: return
    if chosen == state["cap"]["answer"]:
        del captcha_state[user.id]
        missing = await check_force_join(ctx.bot, user.id, cfg["force_channels"])
        text, markup = build_forcejoin(cfg["force_channels"]) if missing else build_tos(cfg)
        await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)
    else:
        state["attempts"] -= 1
        if state["attempts"] <= 0:
            del captcha_state[user.id]
            await q.edit_message_text(" *Too many wrong attempts\\. Send /start to try again\\.*",
                                       parse_mode=ParseMode.MARKDOWN_V2)
        else:
            new_cap = gen_captcha(); state["cap"] = new_cap
            text, markup = build_captcha(new_cap, state["attempts"])
            await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN)

async def cb_verify_join(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    cfg = ctx.bot_data["cfg"]; user = update.effective_user
    missing = await check_force_join(ctx.bot, user.id, cfg["force_channels"])
    text, markup = build_forcejoin(cfg["force_channels"]) if missing else build_tos(cfg)
    await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)

async def cb_tos_accept(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    cfg = ctx.bot_data["cfg"]
    db: Database = ctx.bot_data["db"]
    user = update.effective_user
    try:
        await db.accept_tos(user.id)
        u = await db.get_user(user.id)
        if not u:
            # User doc missing — create it and accept
            await db.upsert_user(user.id, user.username, user.first_name)
            await db.accept_tos(user.id)
            u = await db.get_user(user.id)
        text, markup = build_menu(user.first_name, user.id, u["balance"], cfg)
        await q.edit_message_text(text, reply_markup=markup)
    except Exception as e:
        logger.error(f"cb_tos_accept error: {e}")
        try:
            await q.edit_message_text(
                " *Error loading menu\\. Send /start to try again\\.*",
                parse_mode=ParseMode.MARKDOWN_V2
            )
        except Exception:
            pass

async def cb_tos_decline(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    text, markup = build_tos_declined()
    await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)

async def cb_tos_review(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    text, markup = build_tos(ctx.bot_data["cfg"])
    await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)

async def cb_tos_view(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    text, _ = build_tos(ctx.bot_data["cfg"])
    btns = [[StyledInlineKeyboardButton("← Back to Menu", callback_data="menu")]]
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(btns), parse_mode=ParseMode.MARKDOWN_V2)

async def cb_menu(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    cfg = ctx.bot_data["cfg"]; db: Database = ctx.bot_data["db"]; user = update.effective_user
    u = await db.get_user(user.id)
    text, markup = build_menu(user.first_name, user.id, u["balance"], cfg)
    await q.edit_message_text(text, reply_markup=markup)

async def cb_browse(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    text, markup = build_browse(ctx.bot_data["cfg"])
    await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN)

@answer_once
async def cb_service(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if q.data == "service_telegram":
        ctx.user_data.pop("s2_input", None)
        text, markup = build_server_select(ctx.bot_data["cfg"])
        await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN)
    else:
        await qans(q, "WhatsApp accounts are not available yet.", show_alert=True)

async def cb_server(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer("Loading…")
    if q.data == "srv_1":
        text, markup = build_server1_terms()
        await q.edit_message_text(text, reply_markup=markup)
        return
    server = 1 if q.data == "srv1_agree" else int(q.data.split("_")[1])
    cfg = ctx.bot_data["cfg"]; db: Database = ctx.bot_data["db"]
    api: TGMandiAPI = ctx.bot_data["api"]; user = update.effective_user

    if server == 3:
        accounts = await db.get_s3_accounts()
        text, markup = build_server3(accounts, ctx.bot_data["cfg"])
        await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN)
        return

    try:
        if server == 2:
            lock = country_fetch_locks.get(server)
            if lock is None:
                lock = country_fetch_locks[server] = asyncio.Lock()
            async with lock:
                if server in country_cache:
                    countries = country_cache[server]
                else:
                    remaining = rate_limit_until.get(server, 0.0) - asyncio.get_running_loop().time()
                    if remaining > 0:
                        wait_seconds = math.ceil(remaining)
                        wait_text = esc(f" Server 2 is temporarily rate-limited. Please wait {wait_seconds} seconds, then try again.")
                        await q.edit_message_text(wait_text,
                            reply_markup=InlineKeyboardMarkup([[StyledInlineKeyboardButton("Back", callback_data="browse")]]),
                            parse_mode=ParseMode.MARKDOWN_V2)
                        return
                    await q.edit_message_text("⏳ *Loading countries\\.\\.\\.*",
                        reply_markup=InlineKeyboardMarkup([[StyledInlineKeyboardButton("Back", callback_data="browse")]]),
                        parse_mode=ParseMode.MARKDOWN_V2)
                    countries = await api.get_countries_with_prices(server)
                    country_cache[server] = countries
                    rate_limit_until.pop(server, None)
        else:
            # Preserve the existing Server 1 loading/cache path unchanged.
            if server not in country_cache:
                await q.edit_message_text("⏳ *Loading countries\\.\\.\\.*",
                                           reply_markup=InlineKeyboardMarkup([[StyledInlineKeyboardButton("Back", callback_data="browse")]]),
                                           parse_mode=ParseMode.MARKDOWN_V2)
                countries = await api.get_countries_with_prices(server)
                country_cache[server] = countries
            else:
                countries = country_cache[server]

        u = await db.get_user(user.id)
        if server == 2:
            ctx.user_data["s2_country_page"] = 0
            text, markup = build_server2_country_page(countries, 0, u["balance"], ctx.user_data, ctx.bot_data["cfg"])
        else:
            text, markup = build_country_list(countries, 0, server, u["balance"], ctx.bot_data["cfg"])
        await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)
    except Exception as e:
        logger.error(f"Server {server} error: {e}")
        btns = [[StyledInlineKeyboardButton("Back", callback_data="browse")]]
        error_text = str(e).lower()
        if server == 2 and ("rate_limited" in error_text or "429" in error_text or "too many requests" in error_text):
            rate_limit_until[server] = asyncio.get_running_loop().time() + 120
            friendly = esc(" Server 2 provider is temporarily rate-limited. Please wait at least 2 minutes before trying again.")
            await q.edit_message_text(friendly, reply_markup=InlineKeyboardMarkup(btns),
                                      parse_mode=ParseMode.MARKDOWN_V2)
        else:
            await q.edit_message_text(f" *Error loading server {server}\\.*\n\n`{esc(str(e))}`",
                                       reply_markup=InlineKeyboardMarkup(btns), parse_mode=ParseMode.MARKDOWN_V2)

async def cb_country_list_page(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    _, server_s, page_s = q.data.split("_")
    server = int(server_s); page = int(page_s)
    db: Database = ctx.bot_data["db"]; user = update.effective_user
    countries = country_cache.get(server, [])
    u = await db.get_user(user.id)
    if server == 2:
        text, markup = build_server2_country_page(countries, page, u["balance"], ctx.user_data, ctx.bot_data["cfg"])
    else:
        text, markup = build_country_list(countries, page, server, u["balance"], ctx.bot_data["cfg"])
    await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)

@answer_once
async def cb_country(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    parts  = q.data.split("_")  # country_{server}_{code}_{page}
    server = int(parts[1]); code = parts[2]; page = int(parts[3])
    api: TGMandiAPI = ctx.bot_data["api"]

    # Get flag from cache
    countries = country_cache.get(server, [])
    c_data    = next((c for c in countries if c["code"] == code), None)
    flag      = c_data["flag"] if c_data else ""

    try:
        data = await api.get_accounts(code, page=page + 1)  # API is 1-indexed
        if server == 2:
            ctx.user_data["s2_last_account_page"] = {"country": code, "page": page, "flag": flag, "data": data}
            data = apply_s2_account_filters(data, ctx.user_data)
        text, markup = build_account_list(data, code, flag, page, server, ctx.bot_data["cfg"])
        await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)
    except Exception as e:
        await qans(q, str(e), show_alert=True)

@answer_once
async def cb_account_list_page(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    parts  = q.data.split("_")  # alist_{server}_{code}_{page}
    server = int(parts[1]); code = parts[2]; page = int(parts[3])
    api: TGMandiAPI = ctx.bot_data["api"]
    countries = country_cache.get(server, [])
    c_data    = next((c for c in countries if c["code"] == code), None)
    flag      = c_data["flag"] if c_data else ""
    try:
        data = await api.get_accounts(code, page=page + 1)
        if server == 2:
            ctx.user_data["s2_last_account_page"] = {"country": code, "page": page, "flag": flag, "data": data}
            data = apply_s2_account_filters(data, ctx.user_data)
        text, markup = build_account_list(data, code, flag, page, server, ctx.bot_data["cfg"])
        await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)
    except Exception as e:
        await qans(q, str(e), show_alert=True)

@answer_once
async def cb_account_detail(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    parts  = q.data.split("_")  # acc_{server}_{id}_{country}_{page}
    server = int(parts[1]); acc_id = parts[2]; country = parts[3]; page = int(parts[4])
    api: TGMandiAPI = ctx.bot_data["api"]
    try:
        acc = await api.get_account_detail(acc_id)
        text, markup = build_account_detail(acc, server, country, page, ctx.bot_data["cfg"])
        await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)
    except Exception as e:
        await qans(q, str(e), show_alert=True)

@answer_once
async def cb_buy(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    parts  = q.data.split("_")  # buy_{server}_{id}_{country}_{page}
    server = int(parts[1]); acc_id = parts[2]; country = parts[3]; page = int(parts[4])
    db: Database = ctx.bot_data["db"]; api: TGMandiAPI = ctx.bot_data["api"]
    user = update.effective_user; u = await db.get_user(user.id)

    # Fetch detail to get price
    try:
        acc = await api.get_account_detail(acc_id)
    except Exception as e:
        if server == 2:
            note = f" *{esc('Could not verify this number. No purchase request was sent.')}*"
            current_text = q.message.text if q.message else ""
            current_markup = q.message.reply_markup if q.message else None
            await q.edit_message_text(note + ("\n\n" + current_text if current_text else ""), reply_markup=current_markup, parse_mode=ParseMode.MARKDOWN_V2)
        else:
            await qans(q, str(e), show_alert=True)
        return

    provider_price = acc["price"]
    cfg = ctx.bot_data["cfg"]
    markup_key = "server1_markup_pct" if server == 1 else "server2_markup_pct"
    price = apply_markup(provider_price, markup_key, cfg)

    # Check + atomically reserve bot wallet balance (prevents a double-tap race)
    if u["balance"] < price:
        text, markup = build_insufficient(price, u["balance"])
        await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)
        return
    if not await db.try_deduct(user.id, price):
        u = await db.get_user(user.id)
        text, markup = build_insufficient(price, u["balance"])
        await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)
        return

    # Execute purchase via TGMandi API
    try:
        result = await api.buy_account(acc_id, max_price=round(provider_price * 1.02, 2))
        order  = result["order"]

        order_no = order.get("order_no", "")
        await db.add_order(user.id, f"{order.get('country',country)} — {order.get('phone','')}", price, server,
                           order_no=order_no, phone=order.get("phone", ""))
        await db.add_transaction(user.id, price, "purchase", f"Order {order_no}")

        u2 = await db.get_user(user.id)
        text, markup = build_order_success(order, (u2 or {}).get("balance", 0.0))
        try:
            await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)
        except Exception:
            logger.exception("success render failed for %s", order_no)
            await ctx.bot.send_message(q.message.chat_id,
                f"PURCHASE SUCCESSFUL\nOrder: {order_no}\nPhone: {order.get('phone', '')}\n2FA: {order.get('password') or 'Not set'}")
    except ValueError as e:
        err = str(e)
        if err == "network_error":
            logger.error("buy %s: provider timeout, Rs %s held for user %s", acc_id, price, user.id)
            await notify_owner(ctx, f"⚠ Unconfirmed purchase\nUser: {user.id}\nAccount: {acc_id}\nRs {price} is on hold (provider timeout). Check the provider's orders before refunding.")
            await qans(q, "Could not confirm the purchase. Your funds are on hold, please contact support.", show_alert=True)
            return
        await db.add_balance(user.id, price)  # definite provider failure -> refund the reservation
        if server == 2:
            current_text = q.message.text if q.message else ""
            current_markup = q.message.reply_markup if q.message else None
            if err == "not_available":
                try:
                    countries = country_cache.get(server, [])
                    c_data = next((c for c in countries if c["code"] == country), None)
                    flag = c_data["flag"] if c_data else ""
                    data = await api.get_accounts(country, page=page + 1)
                    text, markup = build_account_list(data, country, flag, page, server, ctx.bot_data["cfg"])
                    note = f" *{esc('That number may have just sold. Refreshed list:')}*"
                    await q.edit_message_text(note + "\n\n" + text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)
                except Exception:
                    note = f" *{esc('That number is no longer available. Go back and reload the list.')}*"
                    await q.edit_message_text(note + ("\n\n" + current_text if current_text else ""), reply_markup=current_markup, parse_mode=ParseMode.MARKDOWN_V2)
            elif err == "insufficient_balance":
                note = f" *{esc('The provider balance is insufficient. Contact the store admin.')}*"
                await q.edit_message_text(note + ("\n\n" + current_text if current_text else ""), reply_markup=current_markup, parse_mode=ParseMode.MARKDOWN_V2)
            elif err == "rate_limited":
                note = f"⏳ *{esc('The provider is rate limiting requests. Wait briefly before trying again.')}*"
                await q.edit_message_text(note + ("\n\n" + current_text if current_text else ""), reply_markup=current_markup, parse_mode=ParseMode.MARKDOWN_V2)
            else:
                note = f" *{esc('Purchase was not confirmed. Check order history before trying again.')}*"
                await q.edit_message_text(note + ("\n\n" + current_text if current_text else ""), reply_markup=current_markup, parse_mode=ParseMode.MARKDOWN_V2)
        elif err == "not_available":
            await qans(q, " Account already sold. Refreshing…", show_alert=True)
            try:
                countries = country_cache.get(server, [])
                c_data    = next((c for c in countries if c["code"] == country), None)
                flag      = c_data["flag"] if c_data else ""
                data = await api.get_accounts(country, page=page + 1)
                text, markup = build_account_list(data, country, flag, page, server, ctx.bot_data["cfg"])
                await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)
            except Exception:
                pass
        elif err == "insufficient_balance":
            await qans(q, " Insufficient balance on API. Contact admin.", show_alert=True)
        else:
            await qans(q, f" Error: {err}", show_alert=True)
    except Exception:
        logger.exception("buy %s failed unexpectedly", acc_id)
        await notify_owner(ctx, f"⚠ Purchase error\nUser: {user.id}\nAccount: {acc_id}\nRs {price} is on hold.")
        await qans(q, "Unexpected error. Your funds are on hold, please contact support.", show_alert=True)

async def cb_bulk_prompt(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    parts = q.data.split("_")  # bulk_{server}_{country}
    server = int(parts[1]); country = parts[2]
    ctx.user_data["bulk_state"] = {"server": server, "country": country}
    text = (
        f" *BULK BUY — {esc(country)}*\n\n"
        "Send: `QUANTITY` or `QUANTITY MAX_PRICE`\n\n"
        "Examples:\n"
        "`10` — buy 10 accounts at any price\n"
        "`5 15.39` — buy 5 accounts, max ₹15\\.39 each\n\n"
        "_Max 50 per request\\._\n\n/cancel to abort"
    )
    btns = [[StyledInlineKeyboardButton("Back", callback_data=f"country_{server}_{country}_0")]]
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(btns), parse_mode=ParseMode.MARKDOWN_V2)

@answer_once
async def cb_otp(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    order_no = q.data.split("_", 1)[1]
    if await ctx.bot_data["db"].order_owned_by_other(update.effective_user.id, order_no):
        await qans(q, "Order not found.", show_alert=True); return
    api: TGMandiAPI = ctx.bot_data["api"]
    try:
        data = await api.get_login_code(order_no)
        code = str(data.get("code", "—"))
        await qans(q, f"OTP: {code}", show_alert=True)
    except Exception as e:
        err = str(e)
        if err == "code_not_found":
            await qans(q, "No OTP received yet. Request it in Telegram first, then tap this button again.", show_alert=True)
        else:
            await qans(q, f"Error: {err}", show_alert=True)

@answer_once
async def cb_end_session(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    order_no = q.data.split("_", 1)[1]
    if await ctx.bot_data["db"].order_owned_by_other(update.effective_user.id, order_no):
        await qans(q, "Order not found.", show_alert=True); return
    api: TGMandiAPI = ctx.bot_data["api"]
    try:
        data = await api.terminate_bot_session(order_no)
        if data.get("manual"):
            await qans(q, f"Manual: {data.get('message','Go to Settings > Devices')}", show_alert=True)
        else:
            await qans(q, " Bot session terminated.", show_alert=True)
    except Exception as e:
        await qans(q, str(e), show_alert=True)

async def cb_wallet(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    db: Database = ctx.bot_data["db"]; user = update.effective_user
    u = await db.get_user(user.id); txns = await db.get_transactions(user.id)
    deposited = sum(t["amount"] for t in txns if t["type"] == "deposit")
    spent     = sum(t["amount"] for t in txns if t["type"] == "purchase")
    text, markup = build_wallet(u["balance"], deposited, spent)
    await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)

async def cb_add_funds(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    text, markup = build_add_funds()
    await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)

async def cb_pay_crypto(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    text = (
        "𝗖𝗥𝗬𝗣𝗧𝗢 𝗗𝗘𝗣𝗢𝗦𝗜𝗧\n\n"
        "ᴇɴᴛᴇʀ ᴛʜᴇ ᴀᴍᴏᴜɴᴛ ʏᴏᴜ ᴡᴀɴᴛ ᴛᴏ ᴀᴅᴅ ᴛᴏ ʏᴏᴜʀ ᴡᴀʟʟᴇᴛ.\n"
        "━━━━━━━━━━━━━━━━━━━━\nMinimum  :  ₹10"
    )
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup([
        [StyledInlineKeyboardButton("Cancel", callback_data="wallet")]
    ]) )

async def cb_deposit_manual(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    cfg = ctx.bot_data["cfg"]; upi = cfg.get("upi_id") or "— not configured, contact support —"
    ctx.user_data["dep_state"] = True
    text = (
        "𝗨𝗣𝗜 𝗗𝗘𝗣𝗢𝗦𝗜𝗧\n━━━━━━━━━━━━━━━━━━━━\n"
        f"Pay to UPI ID: `{esc_code(upi)}`\n\n"
        "After paying, send ONE message:\n`AMOUNT REFERENCE`\n\n"
        "Example:\n`500 UPI2611021234567890`\n\n"
        "_An admin will review and credit your wallet\\._\n\n/cancel to abort"
    )
    await q.edit_message_text(text,
        reply_markup=InlineKeyboardMarkup([[StyledInlineKeyboardButton("Cancel", callback_data="add_funds")]]),
        parse_mode=ParseMode.MARKDOWN_V2)

async def cb_transactions(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    page = int(q.data.split("_")[1]); db: Database = ctx.bot_data["db"]; user = update.effective_user
    txns = await db.get_transactions(user.id)
    text, markup = build_transactions(txns, page)
    await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)

async def cb_orders(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    db: Database = ctx.bot_data["db"]; user = update.effective_user
    orders = await db.get_orders(user.id)
    text, markup = build_orders(orders)
    await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)

async def cb_profile(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    db: Database = ctx.bot_data["db"]; user = update.effective_user
    u = await db.get_user(user.id); orders = await db.get_orders(user.id)
    text, markup = build_profile(u, len(orders))
    await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)

# ── Server 3 ──────────────────────────────────────────────────────────────────

@answer_once
async def cb_s3_account(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    acc_id = int(q.data.split("_")[1]); db: Database = ctx.bot_data["db"]; cfg = ctx.bot_data["cfg"]
    user = update.effective_user; acc = await db.get_s3_account(acc_id)
    if not acc: await qans(q, "Not found.", show_alert=True); return
    u = await db.get_user(user.id)
    shown_price = apply_markup(acc["price"], "manual_markup_pct", cfg)
    text = (
        " *ACCOUNT DETAILS*\n━━━━━━━━━━━━━━━━━━━━\n\n"
        f"Label    : {esc(acc['label'])}\n"
        f"Price    : ₹{ep(shown_price)}\n"
        f"Details : {esc(acc.get('details') or '—')}"
    )
    btns = [
        [StyledInlineKeyboardButton(f" Buy  ₹{shown_price:.2f}", callback_data=f"s3buy_{acc_id}")],
        [StyledInlineKeyboardButton(" Wallet", callback_data="wallet"),
         StyledInlineKeyboardButton("Back",   callback_data="srv_3")],
    ]
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(btns), parse_mode=ParseMode.MARKDOWN_V2)

@answer_once
async def cb_s3_buy(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    acc_id = int(q.data.split("_")[1]); db: Database = ctx.bot_data["db"]; cfg = ctx.bot_data["cfg"]
    user = update.effective_user; u = await db.get_user(user.id)
    acc = await db.get_s3_account(acc_id)
    if not acc: await qans(q, "No longer available.", show_alert=True); return
    charge_price = apply_markup(acc["price"], "manual_markup_pct", cfg)
    if u["balance"] < charge_price:
        text, markup = build_insufficient(charge_price, u["balance"])
        await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2); return
    acc = await db.claim_s3_account(acc_id)  # atomic: only one buyer can win the stock
    if not acc:
        await qans(q, "No longer available.", show_alert=True); return
    if not await db.try_deduct(user.id, charge_price):
        await db.restore_s3_account(acc)
        u = await db.get_user(user.id)
        text, markup = build_insufficient(charge_price, u["balance"])
        await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2); return
    creds = acc.get("credentials") or "No credentials stored."
    try:
        await db.add_order(user.id, acc["label"], charge_price, 3, data=creds)
        await db.add_transaction(user.id, charge_price, "purchase", f"S3: {acc['label']}")
    except Exception:
        logger.exception("S3 bookkeeping failed for account %s", acc_id)
        await notify_owner(ctx, f"⚠ S3 bookkeeping failed (user {user.id}, account {acc_id}).")
    u2 = await db.get_user(user.id)
    try:
        await q.edit_message_text(
            f" *PURCHASE SUCCESSFUL*\n\nAccount : {esc(acc['label'])}\n\n"
            f"```\n{esc_code(creds)}\n```\n\n"
            f"Remaining Balance : ₹{ep((u2 or {}).get('balance', 0.0))}\n\n"
            "_Screenshot this immediately\\._",
            reply_markup=InlineKeyboardMarkup([[StyledInlineKeyboardButton("Menu", callback_data="menu")]]),
            parse_mode=ParseMode.MARKDOWN_V2
        )
    except Exception:
        logger.exception("S3 success render failed for account %s", acc_id)
        await ctx.bot.send_message(q.message.chat_id, f"PURCHASE SUCCESSFUL\nAccount: {acc['label']}\n\n{creds}")

# ══════════════════════════════════════════════════════════════════════════════
#  TEXT HANDLER — Bulk buy + Admin input
# ══════════════════════════════════════════════════════════════════════════════

async def handle_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    cfg = ctx.bot_data["cfg"]; db: Database = ctx.bot_data["db"]
    api: TGMandiAPI = ctx.bot_data["api"]; user = update.effective_user
    text = update.message.text.strip()

    # Admin state
    if user.id == cfg["owner_id"] and ctx.user_data.get("adm_state"):
        await handle_admin_text(update, ctx); return
    # Manual deposit submission
    if ctx.user_data.pop("dep_state", None):
        try: await update.message.delete()
        except Exception: pass
        parts = text.split(None, 1)
        try:
            amount = float(parts[0])
            if not math.isfinite(amount) or amount <= 0: raise ValueError
            reference = parts[1].strip() if len(parts) > 1 else ""
            if not reference: raise IndexError
        except (ValueError, IndexError):
            await ctx.bot.send_message(update.effective_chat.id,
                "Invalid format. Send `AMOUNT REFERENCE`, e.g. `500 UPI2611021234567890`",
                parse_mode=ParseMode.MARKDOWN_V2); return
        dep_id = await db.add_deposit_request(user.id, round(amount, 2), reference)
        await ctx.bot.send_message(update.effective_chat.id,
            f" Submitted deposit request \\#{dep_id} for ₹{esc(f'{amount:.2f}')}\\. Waiting for admin approval\\.",
            parse_mode=ParseMode.MARKDOWN_V2)
        uname = f"@{user.username}" if user.username else str(user.id)
        await ctx.bot.send_message(cfg["owner_id"],
            f"💳 New deposit request #{dep_id}\nUser: {uname} ({user.id})\nAmount: Rs {amount:.2f}\nRef: {reference}",
            reply_markup=InlineKeyboardMarkup([[
                StyledInlineKeyboardButton("✅ Approve", callback_data=f"adm_dep_approve_{dep_id}"),
                StyledInlineKeyboardButton("❌ Reject",  callback_data=f"adm_dep_reject_{dep_id}"),
            ]]))
        return
    s2_input = ctx.user_data.get("s2_input")
    if s2_input:
        await handle_s2_text_input(update, ctx, text, s2_input); return
    # Bulk buy state
    bulk = ctx.user_data.get("bulk_state")
    if bulk:
        try: await update.message.delete()
        except Exception: pass
        country = bulk["country"]; server = bulk["server"]
        parts   = text.split()
        try:
            qty       = int(parts[0])
            max_price = float(parts[1]) if len(parts) > 1 else None
        except ValueError:
            await ctx.bot.send_message(update.effective_chat.id,
                " Invalid format\\. Send `QUANTITY` or `QUANTITY MAX_PRICE`",
                parse_mode=ParseMode.MARKDOWN_V2); return

        qty = max(1, min(qty, 50))
        u   = await db.get_user(user.id)
        if max_price is not None and (not math.isfinite(max_price) or max_price <= 0):
            await ctx.bot.send_message(update.effective_chat.id,
                " Max price must be greater than 0\\.", parse_mode=ParseMode.MARKDOWN_V2); return

        markup_key = "server1_markup_pct" if server == 1 else "server2_markup_pct"
        pricing = cfg.get("pricing") or {}
        pct = float(pricing.get(markup_key, 0) or 0)
        min_margin = float(pricing.get("min_margin", 0) or 0)

        # cap/reserve are in what the USER pays (post-markup); never let the quote-less path skip the balance check.
        cap          = max_price if max_price is not None else math.floor(u["balance"] / qty * 100) / 100
        reserve      = round(cap * qty, 2)
        provider_cap = round(cap / (1 + pct / 100), 2) if cap > 0 else 0
        if cap <= 0 or reserve <= 0 or u["balance"] < reserve or not await db.try_deduct(user.id, reserve):
            u = await db.get_user(user.id)
            await ctx.bot.send_message(update.effective_chat.id,
                f" *INSUFFICIENT BALANCE*\n\nEstimated cost: ₹{ep(reserve)}, have ₹{ep((u or {}).get('balance', 0))}",
                reply_markup=InlineKeyboardMarkup([[StyledInlineKeyboardButton(" Wallet", callback_data="wallet")]]),
                parse_mode=ParseMode.MARKDOWN_V2); return

        ctx.user_data.pop("bulk_state", None)
        msg = await ctx.bot.send_message(update.effective_chat.id,
            f"⏳ *Buying {qty}x {esc(country)} accounts\\.\\.\\.*",
            parse_mode=ParseMode.MARKDOWN_V2)
        try:
            result = await api.bulk_buy(country, qty, provider_cap)
            order_numbers  = [str(o) for o in (result.get("order_numbers") or [])]
            provider_spent = float(result.get("total_spent") or 0)
            user_total = round(max(provider_spent * (1 + pct / 100), provider_spent + min_margin * len(order_numbers)), 2) if order_numbers else 0.0
            diff = round(reserve - user_total, 2)
            if diff > 0:
                await db.add_balance(user.id, diff)
            elif diff < 0:
                await db.deduct_balance(user.id, -diff)
                await notify_owner(ctx, f"⚠ Bulk charge exceeded reserve by Rs {-diff} (user {user.id}).")
            each = round(user_total / len(order_numbers), 2) if order_numbers else 0
            for o_no in order_numbers:
                await db.add_order(user.id, f"BULK {country}", each, server, order_no=o_no)
            await db.add_transaction(user.id, user_total, "purchase", f"Bulk {qty}x {country}")
            result["total_spent"] = user_total  # never show the provider's own cost to the user
            text_out, markup = build_bulk_success(result)
            await ctx.bot.edit_message_text(text_out, update.effective_chat.id, msg.message_id,
                                             reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)
        except ValueError as e:
            err = str(e)
            if err == "network_error":
                logger.error("bulk buy %sx %s: provider timeout, Rs %s held for user %s", qty, country, reserve, user.id)
                await notify_owner(ctx, f"⚠ Unconfirmed BULK purchase\nUser: {user.id}\n{qty}x {country}\nRs {reserve} on hold (provider timeout). Check the provider's orders.")
                await ctx.bot.edit_message_text(
                    " *Could not confirm the bulk purchase\\. Your funds are on hold\\. Contact support\\.*",
                    update.effective_chat.id, msg.message_id, parse_mode=ParseMode.MARKDOWN_V2)
            else:
                await db.add_balance(user.id, reserve)
                await ctx.bot.edit_message_text(
                    f" *Bulk buy failed:* `{esc(err)}`",
                    update.effective_chat.id, msg.message_id, parse_mode=ParseMode.MARKDOWN_V2)

async def cmd_cancel(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data.pop("adm_state", None); ctx.user_data.pop("bulk_state", None); ctx.user_data.pop("s2_input", None); ctx.user_data.pop("dep_state", None)
    try: await update.message.delete()
    except Exception: pass

# ══════════════════════════════════════════════════════════════════════════════
#  ADMIN PANEL
# ══════════════════════════════════════════════════════════════════════════════

def is_owner(user_id: int, cfg: dict) -> bool: return user_id == cfg["owner_id"]

def build_admin_menu(feedback: str = ""):
    top  = f"🛠 *ADMIN PANEL*\n\n{esc(feedback)}\n\n" if feedback else "🛠 *ADMIN PANEL*\n\n"
    text = top + "━━━━━━━━━━━━━━━━━━━━\n\nSelect an action:"
    btns = [
        [StyledInlineKeyboardButton("👥 Users",          callback_data="adm_users_0"),
         StyledInlineKeyboardButton("📦 All Orders",     callback_data="adm_orders_0")],
        [StyledInlineKeyboardButton(" Add Balance",    callback_data="adm_addbal"),
         StyledInlineKeyboardButton("💳 Payments",       callback_data="adm_payments_0")],
        [StyledInlineKeyboardButton("💰 Price Manager",  callback_data="adm_pricing"),
         StyledInlineKeyboardButton("🖥 Server 3 Stock",  callback_data="adm_s3")],
        [StyledInlineKeyboardButton("📡 API Status",     callback_data="adm_apilive"),
         StyledInlineKeyboardButton(" Stats",           callback_data="adm_stats")],
        [StyledInlineKeyboardButton(" Bot Settings",    callback_data="adm_settings"),
         StyledInlineKeyboardButton(" Channels",        callback_data="adm_channels")],
        [StyledInlineKeyboardButton(" Clear Cache",     callback_data="adm_clearcache")],
        [StyledInlineKeyboardButton("✖ Close",            callback_data="adm_close")],
    ]
    return text, InlineKeyboardMarkup(btns)

async def cmd_admin(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    cfg = ctx.bot_data["cfg"]
    if not is_owner(update.effective_user.id, cfg): return
    try: await update.message.delete()
    except Exception: pass
    text, markup = build_admin_menu()
    msg = await update.message.reply_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)
    ctx.user_data["adm_msg"] = msg.message_id

@owner_only
async def adm_close(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    try: await q.message.delete()
    except Exception: pass

@owner_only
async def adm_back(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    ctx.user_data.pop("adm_state", None)
    text, markup = build_admin_menu()
    await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)

@owner_only
async def adm_clearcache(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    country_cache.clear()
    text, markup = build_admin_menu(" Country cache cleared")
    await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)

@owner_only
async def adm_stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    db: Database = ctx.bot_data["db"]; api: TGMandiAPI = ctx.bot_data["api"]
    stats = await db.get_stats()
    try:
        me = await api.get_me()
        api_bal = me["stats"]["balance"]
        api_line = f"API Balance : ₹{ep(api_bal)}\n"
    except Exception:
        api_line = "API Balance : Error\n"
    text = (
        " *STATS*\n━━━━━━━━━━━━━━━━━━━━\n\n"
        f"Total Users     : {stats['total_users']}\n"
        f"Total Orders    : {stats['total_orders']}\n"
        f"Total Revenue   : ₹{ep(stats['total_revenue'])}\n"
        f"S3 Stock Left   : {stats['s3_stock']}\n"
        f"{api_line}"
    )
    btns = [[StyledInlineKeyboardButton("Back", callback_data="adm_back")]]
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(btns), parse_mode=ParseMode.MARKDOWN_V2)

@owner_only
async def adm_users(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    page = int(q.data.split("_")[-1]); db: Database = ctx.bot_data["db"]
    users, total = await db.list_users(page, per_page=10)
    total_pages = max(1, math.ceil(total / 10))
    lines = [f"👥 *USERS* \\({total} total\\)\n━━━━━━━━━━━━━━━━━━━━\n"]
    for u in users:
        uname = f"@{u['username']}" if u.get("username") else "—"
        lines.append(f"`{u['user_id']}` {esc(u['first_name'])} {esc(uname)} — ₹{u['balance']:.2f}")
    text = "\n".join(lines)
    nav = []
    if page > 0: nav.append(StyledInlineKeyboardButton("", callback_data=f"adm_users_{page-1}"))
    nav.append(StyledInlineKeyboardButton(f"{page+1}/{total_pages}", callback_data="noop"))
    if page < total_pages - 1: nav.append(StyledInlineKeyboardButton("", callback_data=f"adm_users_{page+1}"))
    btns = [nav, [StyledInlineKeyboardButton("Back", callback_data="adm_back")]]
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(btns), parse_mode=ParseMode.MARKDOWN_V2)

@owner_only
async def adm_prompt(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer(); action = q.data
    prompts = {
        "adm_addbal":     ("addbal",      " *ADD BALANCE*\n\nSend: `USER_ID AMOUNT`\nExample: `8973653244 500`\n\n/cancel to abort", "adm_back"),
        "adm_s3add":      ("s3add",       "➕ *ADD S3 ACCOUNT*\n\nFormat:\n`LABEL \\| PRICE \\| FLAG \\| CREDENTIALS`\n\nExample:\n`IN\\+91 Aged \\| 25\\.00 \\| 🇮🇳 \\| phone:xxx\\nsession:xxx`\n\n/cancel to abort", "adm_s3"),
        "adm_s3remove":   ("s3remove",    "🗑 *REMOVE S3 ACCOUNT*\n\nSend the account ID:\nExample: `5`\n\n/cancel to abort", "adm_s3"),
        "adm_ch_add":     ("ch_add",      "➕ *ADD CHANNEL*\n\nSend: `NAME \\| @username \\| https://t\\.me/link`\n\n/cancel to abort", "adm_channels"),
        "adm_ch_remove":  ("ch_remove",   "🗑 *REMOVE CHANNEL*\n\nSend the number to remove\\.\n\n/cancel to abort", "adm_channels"),
        "adm_set_name":   ("set_name",    "✏ *SET BOT NAME*\n\nSend the new bot name:\n\n/cancel to abort", "adm_settings"),
        "adm_set_support":("set_support", "✏ *SET SUPPORT LINK*\n\nSend the new support link:\n\n/cancel to abort", "adm_settings"),
        "adm_set_sales":  ("set_sales",   "✏ *SET SALES LINK*\n\nSend the new sales link:\n\n/cancel to abort", "adm_settings"),
        "adm_set_s1_pct":     ("set_s1_pct",     "✏ *SERVER 1 MARKUP %*\n\nSend a number, e\\.g\\. `15` for 15%:\n\n/cancel to abort", "adm_pricing"),
        "adm_set_s2_pct":     ("set_s2_pct",     "✏ *SERVER 2 MARKUP %*\n\nSend a number, e\\.g\\. `15` for 15%:\n\n/cancel to abort", "adm_pricing"),
        "adm_set_manual_pct": ("set_manual_pct", "✏ *SERVER 3 \\(MANUAL\\) MARKUP %*\n\nSend a number, e\\.g\\. `0` for no extra markup:\n\n/cancel to abort", "adm_pricing"),
        "adm_set_min_margin": ("set_min_margin", "✏ *MINIMUM MARGIN \\(₹\\)*\n\nSend the minimum rupee profit enforced per account, e\\.g\\. `1`:\n\n/cancel to abort", "adm_pricing"),
    }
    if action not in prompts: return
    state_key, msg_text, back_cb = prompts[action]
    ctx.user_data["adm_state"] = state_key
    btns = [[StyledInlineKeyboardButton("Back", callback_data=back_cb)]]
    await q.edit_message_text(msg_text, reply_markup=InlineKeyboardMarkup(btns), parse_mode=ParseMode.MARKDOWN_V2)

@owner_only
async def adm_pricing(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer(); cfg = ctx.bot_data["cfg"]
    p = cfg.get("pricing") or {}
    s1 = esc(f"{p.get('server1_markup_pct', 0):.1f}")
    s2 = esc(f"{p.get('server2_markup_pct', 0):.1f}")
    man = esc(f"{p.get('manual_markup_pct', 0):.1f}")
    mm = esc(f"{p.get('min_margin', 0):.2f}")
    text = (
        "💰 *PRICE MANAGER — AUTO PRICING*\n━━━━━━━━━━━━━━━━━━━━\n\n"
        "These percentages are added automatically on top of the provider's price "
        "everywhere an account is shown or bought\\. A minimum rupee margin is also enforced\\.\n\n"
        f"Server 1 \\(Cheap\\)  : {s1}%\n"
        f"Server 2 \\(Good\\)   : {s2}%\n"
        f"Server 3 \\(Manual\\) : {man}%\n"
        f"Min margin \\(₹\\)    : {mm}"
    )
    btns = [
        [StyledInlineKeyboardButton("✏ Server 1 %", callback_data="adm_set_s1_pct"),
         StyledInlineKeyboardButton("✏ Server 2 %", callback_data="adm_set_s2_pct")],
        [StyledInlineKeyboardButton("✏ Server 3 %", callback_data="adm_set_manual_pct"),
         StyledInlineKeyboardButton("✏ Min Margin", callback_data="adm_set_min_margin")],
        [StyledInlineKeyboardButton("Back", callback_data="adm_back")],
    ]
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(btns), parse_mode=ParseMode.MARKDOWN_V2)

@owner_only
async def adm_orders(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    page = int(q.data.rsplit("_", 1)[1]); db: Database = ctx.bot_data["db"]
    per_page = 5
    orders, total = await db.list_all_orders(page, per_page)
    total_pages = max(1, math.ceil(total / per_page))
    if not orders:
        text = f"📦 *ALL ORDERS* \\(0 total\\)\n━━━━━━━━━━━━━━━━━━━━\nNo orders yet\\."
    else:
        lines = [f"📦 *ALL ORDERS* \\({total} total\\) · Page {page+1}/{total_pages}\n━━━━━━━━━━━━━━━━━━━━"]
        for o in orders:
            lines.append(
                f"User `{o['user_id']}` · Server {o.get('server', '—')} · ₹{ep(o['price'])}\n"
                f"`{esc_code(o.get('order_no') or '—')}` · {esc(o.get('created_at', ''))}"
            )
        text = "\n\n".join(lines)
    nav = []
    if page > 0: nav.append(StyledInlineKeyboardButton("◀", callback_data=f"adm_orders_{page-1}"))
    nav.append(StyledInlineKeyboardButton(f"{page+1}/{total_pages}", callback_data="noop"))
    if page < total_pages - 1: nav.append(StyledInlineKeyboardButton("▶", callback_data=f"adm_orders_{page+1}"))
    btns = [nav, [StyledInlineKeyboardButton("Back", callback_data="adm_back")]]
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(btns), parse_mode=ParseMode.MARKDOWN_V2)

@owner_only
async def adm_apilive(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer("Pinging provider…")
    api: TGMandiAPI = ctx.bot_data["api"]
    t0 = time.monotonic()
    try:
        me = await api.get_me()
        latency_ms = round((time.monotonic() - t0) * 1000)
        bal = me.get("stats", {}).get("balance", "—")
        text = (
            "📡 *API STATUS*\n━━━━━━━━━━━━━━━━━━━━\n\n"
            " Status   : 🟢 Online\n"
            f"Latency   : {latency_ms} ms\n"
            f"Provider Balance : ₹{esc(str(bal))}"
        )
    except Exception as e:
        latency_ms = round((time.monotonic() - t0) * 1000)
        text = (
            "📡 *API STATUS*\n━━━━━━━━━━━━━━━━━━━━\n\n"
            " Status   : 🔴 Down\n"
            f"Latency   : {latency_ms} ms\n"
            f"Error     : `{esc_code(str(e))}`"
        )
    btns = [[StyledInlineKeyboardButton("🔄 Re-check", callback_data="adm_apilive")],
            [StyledInlineKeyboardButton("Back", callback_data="adm_back")]]
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(btns), parse_mode=ParseMode.MARKDOWN_V2)

@owner_only
async def adm_payments(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    page = int(q.data.rsplit("_", 1)[1]); db: Database = ctx.bot_data["db"]
    per_page = 5
    deposits, total = await db.list_deposits("pending", page, per_page)
    total_pages = max(1, math.ceil(total / per_page))
    text = f"💳 *PENDING PAYMENTS* \\({total}\\)\n━━━━━━━━━━━━━━━━━━━━"
    if not deposits:
        text += "\n\nNothing pending\\."
    btns = []
    for d in deposits:
        text += (f"\n\n\\#{d['id']} · User `{d['user_id']}`\n"
                 f"₹{ep(d['amount'])} · Ref: {esc(d.get('reference', ''))}")
        btns.append([StyledInlineKeyboardButton(f"✅ Approve #{d['id']}", callback_data=f"adm_dep_approve_{d['id']}"),
                     StyledInlineKeyboardButton(f"❌ Reject #{d['id']}",  callback_data=f"adm_dep_reject_{d['id']}")])
    nav = []
    if page > 0: nav.append(StyledInlineKeyboardButton("◀", callback_data=f"adm_payments_{page-1}"))
    nav.append(StyledInlineKeyboardButton(f"{page+1}/{total_pages}", callback_data="noop"))
    if page < total_pages - 1: nav.append(StyledInlineKeyboardButton("▶", callback_data=f"adm_payments_{page+1}"))
    btns.append(nav); btns.append([StyledInlineKeyboardButton("Back", callback_data="adm_back")])
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(btns), parse_mode=ParseMode.MARKDOWN_V2)

@owner_only
async def adm_dep_resolve(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    action, dep_id_s = q.data.rsplit("_", 1)  # adm_dep_approve_{id} / adm_dep_reject_{id}
    dep_id = int(dep_id_s); approve = action.endswith("approve")
    db: Database = ctx.bot_data["db"]
    dep = await db.resolve_deposit(dep_id, "approved" if approve else "rejected")
    if not dep:
        await qans(q, "Already handled by someone else.", show_alert=True); return
    if approve:
        await db.add_balance(dep["user_id"], dep["amount"])
        await db.add_transaction(dep["user_id"], dep["amount"], "deposit", f"Deposit #{dep_id} approved")
        note = f" Deposit #{dep_id} approved — ₹{dep['amount']:.2f} credited."
        try:
            await ctx.bot.send_message(dep["user_id"], f" Your deposit #{dep_id} of ₹{dep['amount']:.2f} was approved and credited to your wallet.")
        except Exception:
            logger.exception("could not notify user %s of approved deposit", dep["user_id"])
    else:
        note = f" Deposit #{dep_id} rejected."
        try:
            await ctx.bot.send_message(dep["user_id"], f" Your deposit #{dep_id} was rejected. Contact support if you believe this is a mistake.")
        except Exception:
            logger.exception("could not notify user %s of rejected deposit", dep["user_id"])
    await qans(q, note, show_alert=True)
    try:
        await q.edit_message_reply_markup(reply_markup=None)
    except Exception:
        pass

@owner_only
async def adm_s3_menu(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    db: Database = ctx.bot_data["db"]; accounts = await db.get_s3_accounts()
    lines = [f"🖥 *SERVER 3 STOCK* \\({len(accounts)} items\\)\n━━━━━━━━━━━━━━━━━━━━\n"]
    for acc in accounts: lines.append(f"ID `{acc['id']}` — {esc(acc['label'])} — ₹{acc['price']:.2f}")
    text = "\n".join(lines) if accounts else "🖥 *SERVER 3 STOCK*\n\nNo accounts\\."
    btns = [
        [StyledInlineKeyboardButton("➕ Add Account",    callback_data="adm_s3add")],
        [StyledInlineKeyboardButton("🗑 Remove Account", callback_data="adm_s3remove")],
        [StyledInlineKeyboardButton("Back",            callback_data="adm_back")],
    ]
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(btns), parse_mode=ParseMode.MARKDOWN_V2)

@owner_only
async def adm_settings(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer(); cfg = ctx.bot_data["cfg"]
    text = (
        " *BOT SETTINGS*\n━━━━━━━━━━━━━━━━━━━━\n\n"
        f"Bot Name     : {esc(cfg['bot_name'])}\n"
        f"Support Link : {esc(cfg['support_link'])}\n"
        f"Sales Link   : {esc(cfg['sales_link'])}"
    )
    btns = [
        [StyledInlineKeyboardButton("✏ Bot Name",     callback_data="adm_set_name")],
        [StyledInlineKeyboardButton("✏ Support Link", callback_data="adm_set_support")],
        [StyledInlineKeyboardButton("✏ Sales Link",   callback_data="adm_set_sales")],
        [StyledInlineKeyboardButton("Back",          callback_data="adm_back")],
    ]
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(btns), parse_mode=ParseMode.MARKDOWN_V2)

@owner_only
async def adm_channels(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer(); cfg = ctx.bot_data["cfg"]
    lines = [" *FORCE JOIN CHANNELS*\n━━━━━━━━━━━━━━━━━━━━\n"]
    for i, ch in enumerate(cfg["force_channels"], 1):
        lines.append(f"{i}\\. {esc(ch['name'])} — {esc(ch['username'])}")
    btns = [
        [StyledInlineKeyboardButton("➕ Add Channel",    callback_data="adm_ch_add")],
        [StyledInlineKeyboardButton("🗑 Remove Channel", callback_data="adm_ch_remove")],
        [StyledInlineKeyboardButton("Back",            callback_data="adm_back")],
    ]
    await q.edit_message_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(btns), parse_mode=ParseMode.MARKDOWN_V2)

async def handle_admin_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    cfg = ctx.bot_data["cfg"]; db: Database = ctx.bot_data["db"]
    state = ctx.user_data.get("adm_state"); text = update.message.text.strip()
    try: await update.message.delete()
    except Exception: pass
    feedback = ""
    try:
        if state == "addbal":
            parts = text.split()
            uid, amt = int(parts[0]), float(parts[1])
            if amt <= 0 or not math.isfinite(amt):
                raise ValueError("amount must be greater than 0")
            if not await db.get_user(uid):
                raise ValueError("user not found (they must /start first)")
            await db.add_balance(uid, amt)
            await db.add_transaction(uid, amt, "deposit", "Admin credit")
            feedback = f" Added ₹{amt:.2f} to {uid}"
        elif state in ("set_s1_pct", "set_s2_pct", "set_manual_pct", "set_min_margin"):
            val = float(text)
            if val < 0 or not math.isfinite(val):
                raise ValueError("must be a non-negative number")
            key = {"set_s1_pct": "server1_markup_pct", "set_s2_pct": "server2_markup_pct",
                   "set_manual_pct": "manual_markup_pct", "set_min_margin": "min_margin"}[state]
            cfg.setdefault("pricing", {})[key] = val
            save_config(cfg)
            feedback = f" {key} set to {val}"
        elif state == "s3add":
            parts = [p.strip() for p in text.split("|")]
            await db.add_s3_account(parts[0], float(parts[1]), parts[2], parts[3] if len(parts) > 3 else "")
            feedback = f" Added: {parts[0]} @ ₹{float(parts[1]):.2f}"
        elif state == "s3remove":
            await db.remove_s3_account(int(text)); feedback = f" Removed ID {text}"
        elif state == "ch_add":
            parts = [p.strip() for p in text.split("|")]
            cfg["force_channels"].append({"name": parts[0], "username": parts[1], "link": parts[2]})
            save_config(cfg); feedback = f" Added: {parts[0]}"
        elif state == "ch_remove":
            idx = int(text) - 1
            removed = cfg["force_channels"].pop(idx); save_config(cfg); feedback = f" Removed: {removed['name']}"
        elif state == "set_name":
            cfg["bot_name"] = text; save_config(cfg); feedback = f" Bot name: {text}"
        elif state == "set_support":
            cfg["support_link"] = text; save_config(cfg); feedback = " Support link updated"
        elif state == "set_sales":
            cfg["sales_link"] = text; save_config(cfg); feedback = " Sales link updated"
    except Exception as e:
        feedback = f" Error: {e}"
    ctx.user_data.pop("adm_state", None)
    text_out, markup = build_admin_menu(feedback)
    try:
        adm_msg = ctx.user_data.get("adm_msg")
        if adm_msg:
            await ctx.bot.edit_message_text(text_out, update.effective_chat.id, adm_msg,
                                             reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)
    except Exception:
        msg = await update.message.reply_text(text_out, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)
        ctx.user_data["adm_msg"] = msg.message_id

async def cb_noop(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.callback_query.answer()

async def cb_placeholder(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    parts = (q.data or "").split("_")
    kind = parts[0] if parts else ""
    # Country search/filter/sort buttons exist on server 1 and 2. Account filters
    # exist on both as well; do not route server 1 callbacks to Coming Soon.
    if len(parts) >= 2 and parts[1].isdigit() and int(parts[1]) in {1, 2}:
        page = 0
        if len(parts) >= 3 and kind in {"csearch", "cfilter", "csort"}:
            try:
                page = max(0, int(parts[2]))
            except ValueError:
                page = 0
        if kind == "csearch":
            ctx.user_data["s2_country_page"] = page
            ctx.user_data["s2_input"] = {"kind": "country_search"}
            await q.answer()
            await q.edit_message_text(
                "𝗖𝗢𝗨𝗡𝗧𝗥𝗬 𝗦𝗘𝗔𝗥𝗖𝗛\n\nType a country to browse its accounts:\nIndia  or  IN  or  +91",
                reply_markup=InlineKeyboardMarkup([[StyledInlineKeyboardButton("← Back", callback_data="service_telegram")]]),
                parse_mode=None,
            )
            return
        if kind == "cfilter":
            ctx.user_data["s2_filter_return"] = {"view": "countries", "page": page}
            await q.answer()
            text, markup = s2_account_filter_menu(ctx.user_data)
            await q.edit_message_text(text, reply_markup=markup, parse_mode=None)
            return
        if kind == "csort":
            ctx.user_data["s2_country_page"] = page
            await q.answer()
            text, markup = s2_sort_menu(ctx.user_data)
            await q.edit_message_text(text, reply_markup=markup, parse_mode=None)
            return
        if kind == "afilter":
            code = parts[2] if len(parts) >= 3 else ""
            try:
                account_page = max(0, int(parts[3])) if len(parts) >= 4 else 0
            except ValueError:
                account_page = 0
            ctx.user_data["s2_filter_return"] = {"view": "accounts", "country": code, "page": account_page}
            await q.answer()
            text, markup = s2_account_filter_menu(ctx.user_data)
            await q.edit_message_text(text, reply_markup=markup, parse_mode=None)
            return
    await q.answer("Coming soon!", show_alert=True)


async def cb_s2_controls(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    action = q.data or ""
    await q.answer()

    if action == "s2_country_search_cancel":
        ctx.user_data.pop("s2_input", None)
        await edit_s2_country_page(q, ctx, int(ctx.user_data.get("s2_country_page", 0)))
        return
    if action == "s2_input_cancel":
        pending = ctx.user_data.pop("s2_input", {})
        if pending.get("kind") == "country_search":
            await edit_s2_country_page(q, ctx, int(ctx.user_data.get("s2_country_page", 0)))
        else:
            text, markup = s2_account_filter_menu(ctx.user_data)
            await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)
        return

    sort_modes = {
        "s2_sort_name": "name_asc",
        "s2_sort_price_asc": "price_asc",
        "s2_sort_price_desc": "price_desc",
    }
    if action in sort_modes:
        ctx.user_data["s2_sort_mode"] = sort_modes[action]
        await edit_s2_country_page(q, ctx, int(ctx.user_data.get("s2_country_page", 0)))
        return
    if action == "s2_sort_back":
        await edit_s2_country_page(q, ctx, int(ctx.user_data.get("s2_country_page", 0)))
        return

    state = s2_filter_state(ctx.user_data)
    if action == "s2_filter_spam":
        state["spam"] = "Spam Free" if state.get("spam") == "Any" else "Any"
    elif action == "s2_filter_premium":
        values = ["Any", "Premium Only", "Non-Premium"]
        state["premium"] = values[(values.index(state.get("premium", "Any")) + 1) % len(values)]
    elif action == "s2_filter_email":
        values = ["Any", "Has Email", "No Email"]
        state["email"] = values[(values.index(state.get("email", "Any")) + 1) % len(values)]
    elif action in {"s2_filter_origin", "s2_filter_keyword"}:
        kind = "filter_origin" if action.endswith("origin") else "filter_keyword"
        ctx.user_data["s2_input"] = {"kind": kind}
        title = "ORIGIN FILTER" if kind == "filter_origin" else "SEARCH KEYWORD"
        prompt = f"✏ *{title}*\n\nType text to match account metadata\\. Send CLEAR to remove it\\."
        await q.edit_message_text(
            prompt,
            reply_markup=InlineKeyboardMarkup([[StyledInlineKeyboardButton("Back", callback_data="s2_input_cancel")]]),
            parse_mode=ParseMode.MARKDOWN_V2,
        )
        return
    elif action == "s2_filter_reset":
        ctx.user_data["s2_filters"] = dict(S2_FILTER_DEFAULTS)
    elif action == "s2_filter_back":
        target = ctx.user_data.get("s2_filter_return", {"view": "countries", "page": 0})
        if target.get("view") == "accounts":
            await edit_s2_account_page(q, ctx, target.get("country", ""), int(target.get("page", 0)))
        else:
            await edit_s2_country_page(q, ctx, int(target.get("page", 0)))
        return
    else:
        return

    text, markup = s2_account_filter_menu(ctx.user_data)
    await q.edit_message_text(text, reply_markup=markup, parse_mode=ParseMode.MARKDOWN_V2)

# ══════════════════════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════════════════════

async def on_error(update, ctx: ContextTypes.DEFAULT_TYPE):
    logger.error("Unhandled exception", exc_info=ctx.error)
    try:
        if isinstance(update, Update) and update.callback_query:
            await qans(update.callback_query, "Something went wrong. Please try again.", show_alert=True)
    except Exception:
        pass

async def post_init(app: Application):
    db: Database = app.bot_data["db"]
    await db.init_indexes()
    logger.info("MongoDB indexes initialized")

def main():
    cfg = load_config()
    missing = [k for k in ("bot_token", "mongodb_uri", "tgmandi_api_key")
               if not str(cfg.get(k) or "").strip() or str(cfg.get(k)).startswith("YOUR_")]
    if missing:
        raise SystemExit("Missing config: " + ", ".join(missing) +
                         "  (set env vars BOT_TOKEN / MONGODB_URI / TGMANDI_API_KEY or fill config.json)")
    db  = Database(cfg["mongodb_uri"])
    api = TGMandiAPI(cfg)

    app = Application.builder().token(cfg["bot_token"]).concurrent_updates(True).post_init(post_init).build()
    app.bot_data["cfg"] = cfg
    app.bot_data["db"]  = db
    app.bot_data["api"] = api

    app.add_handler(CommandHandler("start",  cmd_start))
    app.add_handler(CommandHandler("admin",  cmd_admin))
    app.add_handler(CommandHandler("cancel", cmd_cancel))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    app.add_handler(CallbackQueryHandler(cb_captcha,           pattern=r"^cap_\d+$"))
    app.add_handler(CallbackQueryHandler(cb_verify_join,       pattern=r"^verify_join$"))
    app.add_handler(CallbackQueryHandler(cb_tos_accept,        pattern=r"^tos_accept$"))
    app.add_handler(CallbackQueryHandler(cb_tos_decline,       pattern=r"^tos_decline$"))
    app.add_handler(CallbackQueryHandler(cb_tos_review,        pattern=r"^tos_review$"))
    app.add_handler(CallbackQueryHandler(cb_tos_view,          pattern=r"^tos_view$"))
    app.add_handler(CallbackQueryHandler(cb_menu,              pattern=r"^menu$"))
    app.add_handler(CallbackQueryHandler(cb_browse,            pattern=r"^browse$"))
    app.add_handler(CallbackQueryHandler(cb_service,           pattern=r"^service_"))
    app.add_handler(CallbackQueryHandler(cb_server,            pattern=r"^(?:srv_\d+|srv1_agree)$"))
    app.add_handler(CallbackQueryHandler(cb_country_list_page, pattern=r"^clist_\d+_\d+$"))
    app.add_handler(CallbackQueryHandler(cb_country,           pattern=r"^country_\d+_[A-Z0-9]+_\d+$"))
    app.add_handler(CallbackQueryHandler(cb_account_list_page, pattern=r"^alist_\d+_[A-Z0-9]+_\d+$"))
    app.add_handler(CallbackQueryHandler(cb_account_detail,    pattern=r"^acc_\d+_.+_[A-Z0-9]+_\d+$"))
    app.add_handler(CallbackQueryHandler(cb_buy,               pattern=r"^buy_\d+_.+_[A-Z0-9]+_\d+$"))
    app.add_handler(CallbackQueryHandler(cb_bulk_prompt,       pattern=r"^bulk_\d+_[A-Z0-9]+$"))
    app.add_handler(CallbackQueryHandler(cb_otp,               pattern=r"^otp_"))
    app.add_handler(CallbackQueryHandler(cb_end_session,       pattern=r"^endsession_"))
    app.add_handler(CallbackQueryHandler(cb_s3_account,        pattern=r"^s3acc_\d+$"))
    app.add_handler(CallbackQueryHandler(cb_s3_buy,            pattern=r"^s3buy_\d+$"))
    app.add_handler(CallbackQueryHandler(cb_wallet,            pattern=r"^wallet$"))
    app.add_handler(CallbackQueryHandler(cb_add_funds,         pattern=r"^add_funds$"))
    app.add_handler(CallbackQueryHandler(cb_pay_crypto,        pattern=r"^pay_crypto$"))
    app.add_handler(CallbackQueryHandler(cb_deposit_manual,     pattern=r"^deposit_manual$"))
    app.add_handler(CallbackQueryHandler(cb_transactions,      pattern=r"^txns_\d+$"))
    app.add_handler(CallbackQueryHandler(cb_orders,            pattern=r"^orders$"))
    app.add_handler(CallbackQueryHandler(cb_profile,           pattern=r"^profile$"))
    app.add_handler(CallbackQueryHandler(adm_back,             pattern=r"^adm_back$"))
    app.add_handler(CallbackQueryHandler(adm_close,            pattern=r"^adm_close$"))
    app.add_handler(CallbackQueryHandler(adm_clearcache,       pattern=r"^adm_clearcache$"))
    app.add_handler(CallbackQueryHandler(adm_stats,            pattern=r"^adm_stats$"))
    app.add_handler(CallbackQueryHandler(adm_users,            pattern=r"^adm_users_\d+$"))
    app.add_handler(CallbackQueryHandler(adm_s3_menu,          pattern=r"^adm_s3$"))
    app.add_handler(CallbackQueryHandler(adm_settings,         pattern=r"^adm_settings$"))
    app.add_handler(CallbackQueryHandler(adm_channels,         pattern=r"^adm_channels$"))
    app.add_handler(CallbackQueryHandler(adm_pricing,          pattern=r"^adm_pricing$"))
    app.add_handler(CallbackQueryHandler(adm_orders,           pattern=r"^adm_orders_\d+$"))
    app.add_handler(CallbackQueryHandler(adm_apilive,          pattern=r"^adm_apilive$"))
    app.add_handler(CallbackQueryHandler(adm_payments,         pattern=r"^adm_payments_\d+$"))
    app.add_handler(CallbackQueryHandler(adm_dep_resolve,      pattern=r"^adm_dep_(approve|reject)_\d+$"))
    app.add_handler(CallbackQueryHandler(adm_prompt,
        pattern=r"^(adm_addbal|adm_s3add|adm_s3remove|adm_ch_add|adm_ch_remove|adm_set_name|adm_set_support|adm_set_sales|"
                 r"adm_set_s1_pct|adm_set_s2_pct|adm_set_manual_pct|adm_set_min_margin)$"))
    app.add_handler(CallbackQueryHandler(cb_s2_controls, pattern=r"^s2_"))
    app.add_handler(CallbackQueryHandler(cb_placeholder,
        pattern=r"^(csearch|cfilter|csort|afilter)_"))
    app.add_handler(CallbackQueryHandler(cb_noop, pattern=r"^noop$"))
    app.add_error_handler(on_error)

    logger.info("Bot polling…")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
