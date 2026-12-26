# Telegram Premium Subscription Bot

Sells timed access to premium Telegram groups and channels with Telegram Stars,
with referral rewards and a button-based admin panel.
Python 3.12+, aiogram 3, SQLite. Uses long polling: no domain, webhook or open port.

## Required configuration

Only two variables:

```
BOT_TOKEN=token from @BotFather
ADMIN_ID=your numeric Telegram user ID (ask @userinfobot)
```

Everything else is set inside Telegram with `/admin`. The database is created at
`data/bot.db` on first start.

## Deploy on an Ubuntu VPS

```bash
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/escrrowtel-lang/Premium-group-management.git
cd Premium-group-management
sudo bash deploy.sh
```

For a private repository, `git clone` asks for your GitHub username and a
[personal access token](https://github.com/settings/tokens) as the password.

The script installs Python 3.12 if needed, asks for the two values (stored in
`/etc/premiumbot.env`, readable by root only), and starts the `premiumbot`
systemd service.

| Task | Command |
|---|---|
| Status | `sudo systemctl status premiumbot` |
| Live logs | `sudo journalctl -u premiumbot -f` |
| Restart | `sudo systemctl restart premiumbot` |
| Update | `git pull && sudo bash deploy.sh` |
| Change token | `sudo nano /etc/premiumbot.env`, then restart |
| Backup | `sudo systemctl stop premiumbot && sudo cp -a /opt/premiumbot/data ~/bot-backup && sudo systemctl start premiumbot` |

Run only one copy of the bot per token.

### Run locally or with Docker

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # edit it
python main.py
```

```bash
docker build -t premiumbot .
docker run -d --restart unless-stopped --env-file .env -v premiumbot-data:/app/data premiumbot
```

## First-time setup in Telegram

1. Send `/start` to your bot, then `/admin`.
2. Add the bot as **administrator** to each chat. It then messages you with
   buttons to mark the chat as a **new Paid channel**, the Main group or the
   Advanced group. Main and Advanced can also be set under **Groups & Channels**;
   paid channels are managed under **Subscriptions**. Both screens report missing
   permissions.

   | Chat | Bot permissions |
   |---|---|
   | Main group / channel | *Invite users via link* (to receive join requests); *Ban users* if bans should apply |
   | Paid channels, Advanced group | *Invite users via link*, *Ban users* |
   | Channel used for onboarding prompts | *Post messages* |

3. Set the **Main group invite link**.
4. Open **Subscriptions** and add each paid channel: name, description, chat, free
   trial minutes and its own plans (days and Stars price). The built-in *All access*
   plans (1 Day = 15 Stars enabled; 7, 30 days and Lifetime disabled) sell one pass
   for every channel; disable them if you sell channels separately.
5. Set the **Custom Link** and **Fast Access** links. Fast Access opens your link
   directly: the bot asks for no payment there. If it is a Telegram Stars monthly
   subscription link, do not also add that chat as a paid channel.
6. Set your `/paysupport` and `/terms` texts under **Bot Settings**.

## How it works

### Joins and the welcome message
Telegram sends membership updates to every bot that administers a chat, whoever
approved the join. So an independent auto-accept bot needs no changes or
integration: just make this bot an admin of the main group too.

Telegram does **not** let a bot message someone who never started it. Users who
already pressed Start get the welcome privately when they join. For others you
can enable **Post onboarding prompt** (Welcome Editor): a short, auto-deleted
message in the chat with a "Open my dashboard" button. It shows only the first
name; status and referral data stay private.

### Instant message on a join request
When the invite link requires approval, the bot messages the requester as soon as
the request arrives, even if they never pressed Start. Telegram allows this only
for 5 minutes and only while the request is pending. If an auto-accept bot
approves first, the message can fail. For a guaranteed order, turn auto-accept
off for that chat and enable **Approve main requests after DM** (Welcome Editor).

This does not open a lasting chat. Buttons in that message therefore open the
bot, so the user presses Start and can receive later reminders.

In a paid channel an unpaid requester gets a message with a buy button and their
request stays pending; the bot approves it the moment payment arrives (or an admin
grants access). On expiry the message names the channel and has a buy button.

### Paid channels and free trials
Every paid channel has its own name, description, plans and trial length. Users
choose from a catalog (`/buy`), read the description and pick a plan. A plan buys
only that channel; an *All access* plan or referral reward days open all of them.

**Free trial** (per channel, once per person, minutes set by you; use 2 to test):
the user taps *Free trial*, sends a join request through the bot's link, and the
bot approves it, saying the trial has started. The clock starts at approval. When
it ends the bot removes them (they can come back after paying) and tells them to
buy. Admins always have access, so test with a non-admin account. The expiry check
runs every 15 seconds, so removal can lag by up to about half a minute.

### Free trial and only-you messages
A new joiner or requester of the main or a premium chat gets **1 free day** once,
if they never had a subscription (Welcome Editor, 0 turns it off). Premium
requests made through the bot's link are then approved, and the user is removed
when the day ends unless they paid.

In groups the bot also posts the full welcome dashboard, visible only to the new
member. Its payment button opens the Stars sheet right there. Telegram does
not offer this in channels, where only the private message applies.

The **Advanced group** uses only the static link you set. The bot never creates a
link for it and never approves or declines its join requests.

### Paid posts

Sell a single message (text, photo, video, file…) for Stars, without any channel subscription.
In the panel open **Payment Management → Paid posts → New paid post**, enter `title | price`,
then press **Content** and send the locked message. Share the link shown on the post screen
(`t.me/<bot>?start=pp_<id>`) or press **Post teaser to a chat** to publish a teaser with an
Unlock button in any chat where the bot may post. After payment the content is copied to the
buyer, with forwarding and saving blocked unless you switch **Protection** off. Buyers can open
the link again to get it again. Refunding a purchase takes the unlock back. Keep the content
message in your chat with the bot: the bot copies it from there.

### Captcha for new members

Off by default. Turn on **Groups & Channels → Captcha for new members** to mute everyone who joins
the main group until they press the button. Those who do not press it within the time limit are
removed (they can rejoin and try again). People who passed once are never asked again. The bot
needs the *Restrict members* and *Delete messages* admin rights.

### Referrals
**Share** sends the member's own join-request link to the group or channel they
are in (the bot needs *Invite users via link*). A friend's join request through
that link counts for the sharer; turn **Count share when request arrives** off to
count only after approval. Without that permission the bot link is shared instead.
The rules below describe the bot link.

A referral counts once, when all of these hold:
- the invited account is new to the bot and was not already in the main group;
- it is not the referrer;
- Telegram confirms it joined the main group.

The last condition can be switched off under Referral Settings. Until a Main
group is set, referrals stay pending. Only one row per invited account is kept.
Defaults: 3 referrals = 1 day; 10 = Advanced Group; 15 = 7 extra days.
Fake accounts cannot be fully detected by any bot; keep rewards modest.

### Premium access
The bot creates invite links that require a join request, and approves only
entitled users, so a forwarded link gives no access. It does not touch requests
made through other links. **Do not let your auto-accept bot manage premium or
advanced chats**: it would approve people who have not paid.

A *static link* set for a chat is only used when no chat ID is set or the bot
cannot create a link; static links are not access-controlled and expired users
are not removed without a chat ID.

Expired users are removed (then unbanned so they can return after renewing).
Administrators are never removed. Members you added by hand who never had a
subscription are not touched.

### Payments
Invoices use currency `XTR`. Pre-checkout re-validates the buyer, plan and price.
Access is granted only on Telegram's successful-payment update, and the unique
charge ID prevents double processing. Every 10 minutes the bot compares
Telegram's Star transactions with its records and applies any missed payment or
refund. Refunds from the panel remove the purchased access.

**Stars Earnings** shows two different numbers: sales recorded by this bot, and
the live balance Telegram reports.

## Admin panel

Dashboard, User Management, Subscriptions, Payment Management, Stars Earnings,
Referral Settings, Milestones, Welcome Editor, Button Editor, Fast Access,
Custom Link, Groups & Channels, Broadcast, User Logs, Payment Logs, Statistics,
Bot Settings. Only `ADMIN_ID` can add or remove other admins (Bot Settings → Admins).
`/cancel` aborts any text input.

## Project layout

```
main.py  config.py  database.py
handlers/     Telegram updates (admin/ = panel)
services/     business rules, payments, referrals, background worker
keyboards/    inline keyboards
middlewares/  user tracking, bans, throttling
utils/        logging, validation, formatting
tests/        unit and end-to-end tests
deploy/       systemd unit
```

To move to PostgreSQL later, replace the `Database` class in `database.py` and
adapt the schema and `?` placeholders.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

`tests/test_bot.py` drives the real aiogram dispatcher against a fake Telegram
API. GitHub Actions runs everything on each push. No test talks to real Telegram,
so do one real 15-Star purchase (and refund it) after deploying.

## Limitations

- A running broadcast stops if the bot restarts.
- A half-finished admin text input is forgotten on restart.
- Updates are processed one at a time, which suits small and medium communities.
