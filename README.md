# ᎬɢᴏɪꜱᴛɪᏟ 𝙽ᴜᴍ 𝚂ᴛᴏʀᴇ !! — Setup Guide

## Files
```
main.py           ← bot logic, all handlers
config.py         ← load/save config.json
database.py       ← MongoDB Atlas (motor async)
nobelots_api.py   ← API wrapper (mock until you have key)
config.json       ← auto-created on first run
requirements.txt
```

## Setup

```bash
pip install -r requirements.txt
```

Open config.json (auto-created on first run) and fill:
```json
{
  "bot_token": "YOUR_BOT_TOKEN_HERE"
}
```
MongoDB URI already filled in. Everything else editable from /admin.

```bash
python main.py
```

## Admin Panel

Send `/admin` in bot (owner only — user ID 8973653244).

| Action | How |
|---|---|
| View users | Users → paginated list |
| Add balance | Add Balance → send `USER_ID AMOUNT` |
| Add S3 account | S3 Stock → Add → `LABEL \| PRICE \| FLAG \| CREDENTIALS` |
| Remove S3 account | S3 Stock → Remove → send ID |
| Change bot name | Settings → Bot Name |
| Change support link | Settings → Support Link |
| Change sales link | Settings → Sales Link |
| Add force-join channel | Channels → Add → `NAME \| @username \| link` |
| Remove force-join channel | Channels → Remove → send number |
| View stats | Stats |

## MongoDB Collections (auto-created)
- `users` — all bot users
- `orders` — purchase history
- `transactions` — deposits + spends
- `s3_accounts` — manually added accounts (Server 3)
- `counters` — auto-increment IDs

## Bot Flow
```
/start
  → Math CAPTCHA (random addition, 4 buttons, 2 attempts)
  → Force Join (all channels from config)
  → Terms of Service
  → Main Menu (permanent after first pass)

Menu:
  Browse → Server 1/2 (Nobelots API, mock until key added)
         → Server 3 (manual accounts from admin)
  Wallet → Add Funds / Transactions
  My Orders
  Profile
  Sales / Support (external links)
  Terms of Service (read-only)
```

## When Nobelots API key arrives
Set `nobelots_api_key` in config.json.
In `nobelots_api.py` uncomment real API blocks, remove mock blocks.

## All messages edit in place — zero new messages after /start.
