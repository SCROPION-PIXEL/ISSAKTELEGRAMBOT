# Telegram Group Pulse Bot

Group Pulse is a Telegram group bot with separate member and administrator command menus. Rankings, rewards, profiles, and activity use dark dashboard panels; simple information, links, settings, and moderation actions use concise text messages. Members have a limited private-chat exception for cashout only.

## Start it

1. Create a bot with [@BotFather](https://t.me/BotFather) and copy its token.
2. Create a virtual environment and install the requirements:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

3. Copy `.env.example` to `.env`, then add the Telegram token and your approved group ID:

   ```powershell
   Copy-Item .env.example .env
   notepad .env
   ```

   The bot is locked by default. Add only the group IDs you personally approve:

   ```text
   APPROVED_GROUP_IDS=-1001234567890
   BOT_OWNER_CONTACT=@your_telegram_username
   ```

   Replace `@your_telegram_username` with your exact public Telegram username. For multiple approved groups, separate immutable IDs with commas. To find an ID safely, start the bot once with the list empty, send any normal message in the intended group, and copy the `Ignored unapproved group: id=...` value from the bot's server log into `.env`. Restart the bot afterward.

4. Start the bot:

   ```powershell
   .\.venv\Scripts\python.exe bot.py
   ```

5. Add the bot to a group and make it an administrator. Give it **Delete messages** for anti-flood, **Ban users** for `/ban` and `/unban`, and **Restrict members** for `/mute` and `/unmute`.
6. In BotFather, disable **Group Privacy** with `/setprivacy`; this lets the bot count activity and apply anti-flood protection.

## Approved-group lock

The bot responds, moderates, stores activity, and processes commands only in exact chat IDs listed in `APPROVED_GROUP_IDS`. When someone adds it to another group, it posts an access notice with the public `BOT_OWNER_CONTACT` username at most once every six hours, then refuses every command, moderation action, panel, and data write in that group. Group names are not used for approval, so copying your group name cannot bypass the lock. Telegram may still show the bot's command menu because that menu is platform-wide, but commands in an unapproved group do nothing.

## Member commands

| Command | Purpose |
| --- | --- |
| `/start` | Opens the Group Pulse welcome panel. |
| `/claim` | Claims the daily virtual-point reward. |
| `/cashout` | Starts a private, owner-reviewed withdrawal request from your group's balance. |
| `/streak` | Shows the active top-10 daily-claim streaks. Members outside the top 10 receive their own streak, total claims, and active position below the panel. |
| `/refer` | Shows a personal referral code, or records another member's `REF-...` code. |
| `/guide` | Shows the commands available to the current user. |
| `/rules` | Shows the group rules. |
| `/topchatters` | Shows the top five all-time chatters: a first/second/third stage plus two numbered contenders. |
| `/chatters` | Shows the top 10 chatters side by side for today and this month, followed by the requesting member's position in both periods. |
| `/leaderboard` | Shows the top 10 members with the highest virtual-point balances. |
| `/toprefers` | Shows the qualified referral ranking. |
| `/report` (reply) | Reviews the replied-to text or caption with the configured AI moderation service. The bot shows an in-progress notice, then records one automatic warning for the reported member only when the review flags the content. Multiple reports of the same message cannot create duplicate warnings. |
| `/bugreport <details>` | Stores a bug report for the administrator queue and removes the source message when the bot has Delete messages permission. |
| `/me` | Shows the requesting member's identity card with profile photo or initial, points, rank, and message totals for today/month/all time. |
| `/activity` | Shows personal activity and rating. |
| `/supporter` | Shows the virtual-point supporter tier. |
| `/mywarns` | Shows active warnings. |
| `/myrace` | Shows the personal chatter-race position. |
| `/quotex_po` | Opens the configured Quotex & PO resource. |

A referral becomes qualified after the existing consecutive-claim and accepted-message requirements are met. General member private-chat commands remain blocked; `/cashout` opens a user-bound private checkout only.

## Cashout requests

Restart the bot after this update. No extra wallet keys, payment service, or API credentials are required: this feature records requests for **manual payment by the group owner**, not automatic cryptocurrency transfers.

1. The owner opens the bot privately and presses **Start** once so Telegram can deliver requests. Members send `/cashout` in an approved group. If the bot cannot message the member yet, its **Open cashout** button opens a personal Start link. The link works only for the requesting member; drafts expire after 30 minutes or a bot restart.
2. Enter whole coins between **10,000 and 50,000**. The agreed rate is **250 coins = $1**: the minimum is **$40**, and the maximum is **$200** per request. Fractional USD cents are rounded to the nearest cent.
3. Choose BTC, GRAM, USDT/BEP20, USDT/TRC20 (TRON), SOL, Litecoin (LTC), USDC/TRC20, USDT/GRAM, BNB, or TRON. Send a **public receiving address**, never a password, private key, or seed phrase. These labels are not a guarantee of current asset/network support. GRAM and USDT/GRAM in particular require clarification; the owner must verify the exact asset, network, and address before paying. The bot does not validate addresses on-chain or fetch exchange rates.
4. Review the coins, USD value, method, and address, then press **Confirm request**. The database atomically removes those coins from the spendable balance and stores the reservation. Repeated confirmation clicks cannot reserve them twice. `/cancel` abandons an unconfirmed draft only.
5. The current group owner receives the request privately with **Approve for manual payment** and **Reject and return coins** buttons. Approval does not send money or deduct again. After making payment separately, the owner presses **Mark paid**. Rejection/cancellation returns the reserved coins exactly once. Members receive private status updates; request details and addresses are not published in the group.

The owner can use `/cashouts` to recover pending and approved-but-unpaid requests after a restart. The private inbox has page buttons for more than 20 requests; `/cashouts 2` also opens page 2. Only the actual current group owner can review requests; this command cannot be delegated to administrators. If initial owner delivery fails, the reservation is returned. Stored requests survive bot restarts: keep the existing SQLite database on persistent storage when deploying to Railway, and run only one polling bot instance.

Member private access is limited to the active cashout steps and `/cancel`; it does not open administrator commands or other private member commands. Cashout checks approved-group access, current membership, and administrator cashout command/benefit permissions. The **Cashout** benefit is OFF by default for administrators and the owner; enable it explicitly in `/permissions` if needed.

For financial safety, `/reset` and `/erase` refuse to remove records with unresolved reservations. Resolve these in `/cashouts` first. Completed/rejected requests and their hold/refund ledger entries are retained for audit even after a record reset. Wallet addresses and request records are sensitive: restrict access to the database and backups.

## Administrator commands

Administrators see every member command above plus these controls in Telegram's `/` menu:

| Command | Purpose |
| --- | --- |
| `/grant <points>` (reply) | **Telegram group owner only.** Grants virtual points to the replied-to member. It is shown only in the owner’s command menu. |
| `/setbal <coins>` (reply) | **Actual group owner only; cannot be delegated.** Sets only the replied member's available coin balance to the supplied non-negative amount, including `0`. The command is deleted and the amount is confirmed privately to the owner; it is never announced in the group. Messages, claims/streaks, warnings, history, and cashout reservations are unchanged. |
| `/hidecom` | **Actual group owner only; cannot be delegated.** Deletes the group command and opens a private visibility dashboard. The owner can show or hide member/admin commands globally or override them for the current approved group. |
| `/mute [minutes]` (reply) | Mutes the replied-to member. |
| `/unmute` (reply) | Restores the replied-to member's messaging permissions. |
| `/warn [reason]` (reply) | Admins and the owner can record a warning; three active warnings in a UTC day trigger a 24-hour mute. |
| `/unwarn` (reply) | Admins and the owner can clear every active warning for the replied-to member in this group. Does not remove an existing mute; use `/unmute` for that. |
| `/ban` (reply) | Bans the replied-to member. |
| `/unban <user ID>` | Unbans a member using their numeric Telegram user ID. |
| `/antiflood on\|off\|status` | Deletes excess non-admin messages over 6 in 10 seconds; it never auto-bans. |
| `/antiraid on\|off\|status` | Alerts the group when more than 8 accounts join in 60 seconds; it never auto-bans. |
| `/blocksticker` (reply to a sticker or emoji) | Blocks a sticker's complete pack, one Telegram custom emoji, or one ordinary emoji in this group. Matching future content is automatically deleted. |
| `/erase` (reply) | **Telegram group owner only.** Permanently resets the replied member's stored bot data for this group and removes an active mute when possible. |
| `/purge` (reply) | **Telegram group owner only.** Deletes all bot-tracked messages newer than the replied message (the messages below it), including text and media. |
| `/cashouts` | **Actual group owner only.** Delivers pending cashout requests privately for review and manual payment. |

Active warnings are capped at three per member per UTC day. At the limit, further violations notify admins privately without adding a fourth warning or extending the existing mute. `/unwarn` immediately returns the counter to zero and closes pending member reports against that member so an older in-flight review cannot restore cleared warnings. New violations after the reset can receive new warnings.

The bot registers separate Telegram command scopes when it starts: members see only the member commands, while group administrators see the member and administrator commands. The old command menu is cleared.

## Owner balance assignment

For a **balance-only** assignment, reply to the member and send `/setbal <coins>` (for example, `/setbal 500` or `/setbal 0`). It is visible only in the owner's group command menu. The group command is deleted immediately and the result is sent only to the owner's private chat; if the owner has not started the bot privately, no balance details are posted in the group. It updates only that member's stored available coins in the current group; it does not erase the coin ledger, claims, warnings, history, cancel cashouts, or affect other groups. Existing cashout holds remain intact, so a later owner rejection can still return those reserved coins. Future rewards can increase the balance normally. Restart the bot to enable this command.

## Owner command visibility

The actual group owner can send `/hidecom` in an approved group. The bot deletes the group message and sends the dashboard privately. If the owner has not started the bot privately, it posts only a Start reminder and no settings. Each command can be switched for **all members**, **all administrators**, **members of this group**, or **administrators of this group**. A group-specific setting overrides its global setting; the dashboard is scoped to the group where `/hidecom` was sent. This changes Telegram's slash-menu visibility and removes matching entries from the in-chat `/panel` command list and buttons. Typed commands still pass the normal approved-group, role, and permission checks, and hiding a command does not grant or revoke its authority. `/hidecom` itself remains owner-only and cannot be delegated.

The actual Telegram group owner can reply to a member and use `/erase`. It permanently removes that member's Group Pulse records for the current group: virtual points, daily claims and streaks, message/activity totals, game history, referrals, warnings, reports, and point history. The bot also removes an active mute when it has **Restrict members** permission. This does not delete the member's existing Telegram chat messages and it does not affect the same member's records in another group.

## Silent owner reset

The actual Telegram group owner can send `/reset` in an approved group to start fresh group records. The bot deletes the command and sends a confirmation **only in the owner's private chat**. Press **Confirm reset to zero** within ten minutes. Open the bot privately and press Start first; if private delivery or command deletion fails, no reset occurs and nothing is announced publicly. `/reset` is visible only in the owner's group command menu and cannot be delegated through `/permissions`.

The reset clears every member's coins, message/activity totals, claims/streaks, referrals, games, warnings, moderation/bug reports, welcome-bonus history, tracked-message index, and stored conversation/spam context **in that group only**. Other groups are untouched. Rules, moderation filters, administrator permissions, approved shared links, existing personal referral links, and the banned-member directory are preserved. Actual Telegram chat messages, bans, and active mutes are not changed. Old in-flight AI reviews are prevented from restoring the cleared records.

Before deletion, a group-scoped JSON snapshot is saved under `data/reset-backups/` (or beside the configured database). Failure to write that backup aborts the reset. The database changes are transactional; a failure rolls back the reset. Backups contain member records and should remain private. They can be used for manual recovery. No live reset is performed by installing this feature; the owner must confirm it in Telegram. Restart the bot to enable the new command.

## Owner permission dashboard

The actual Telegram group owner sends `/permissions` in an approved group. The bot deletes that command and sends the controls **privately** to the owner. Open the bot privately and press **Start** once before using this command; Telegram cannot deliver the dashboard until you do. If needed, only a Start-link notice appears in the group—not the settings or dashboard.

Select an administrator (or yourself), then choose **Commands** or **Benefits**. Tap an ON/OFF button to save immediately. Commands include member information commands, moderation controls, and delegatable owner controls such as `/grant`, `/erase`, `/purge`, `/clear`, and `/banned`. Default administrators keep moderation and member commands, but owner-only controls are OFF until delegated. The actual owner always keeps all command rights, and `/permissions` itself cannot be delegated.

Benefits are independently selectable: daily claims/streaks, referral earnings, message activity/participation points, receiving granted points, and joining bonuses. They start OFF for administrators and the owner. Activity credit participates in activity rankings; earned points determine existing supporter tiers. This does not invent new supporter bonuses or change reward amounts. Disabling a benefit stops future earnings rather than deleting previously earned balances or activity. Joining bonuses retain the existing one-time join rules; enabling that switch does not retroactively issue a bonus.

Permissions persist in SQLite separately for each group and administrator. Their group `/` menu is refreshed after changes, but server-side checks also reject manually typed disabled commands and disallowed Mini App claim/point-transfer requests. Telegram may briefly cache an older command menu. If every command is disabled, a harmless `/start` contact-owner entry remains in the menu; executing it is still blocked. Demoting an administrator removes their saved grants so re-promotion cannot silently restore elevated access. The bot's own Telegram administrator rights are still required for bans, mutes, and deletions.

Restart the bot after installing this update. If the Mini App is running separately, restart that service too.

## Mini App maintenance

`/app` currently replies that the app is under maintenance by the staff team. It does not open the Mini App while maintenance is active.

## Owner message purge behavior

The actual Telegram group owner can reply to a message and send `/purge`. The bot deletes every later message it has tracked in the current group—the messages below the reply, including text, photos, videos, audio, documents, stickers, and other received message types. The replied message itself and older messages are left in place. Telegram does not let bots fetch arbitrary old chat history, so purge coverage begins only after this version has started and the bot has received the messages. The bot must have **Delete messages** permission; Telegram may also refuse individual messages because of its own age or service-message restrictions.

## Sticker-pack blocking

An administrator can reply to an inappropriate ordinary sticker and send `/blocksticker`. The bot records that exact Telegram sticker-pack name for the current group and silently deletes any later sticker from the same pack, including stickers sent by administrators. The same command also blocks a replied Telegram custom emoji by its unique Telegram ID; any later message containing it is deleted. To block an ordinary Unicode emoji, reply to a message containing only that single emoji (for example, `👍`) and use `/blocksticker`; later messages containing it are deleted. This requires the bot's **Delete messages** permission.

## Automatic language and scam policy

After Telegram confirms the automatic **24-hour mute at three warnings**, the bot immediately resets that member's active warnings to **0/3** in that group. Served warnings remain archived for moderation history. If the mute fails or is not confirmed, warnings stay at 3/3 for administrator review. This applies to `/warn`, AI-reviewed reports, and automatic moderation warnings. The next warning starts a fresh count, and resetting warnings never removes or shortens the 24-hour mute.

The configured policy covers the supplied profanity, sexual-solicitation, credential-request, scam, and unwanted-promotion words and phrases. A non-admin message containing an exact listed word or phrase is deleted and creates an automatic warning. At the third active warning, the bot automatically mutes the member for 24 hours. Every member's warning count resets at **00:00 UTC** each day; a background task archives old warnings, and warning queries exclude previous UTC days even if the bot was offline at midnight. Resetting warnings does not shorten a mute. Further active warnings notify group administrators privately for review; the bot never bans automatically. Administrators are exempt from the automatic word policy. The 24-hour warning mute is fixed; an old `AUTO_MUTE_MINUTES` value in `.env` does not override it.

## AI-assisted member reports

Members use `/report` by replying to a member's text or caption. The bot immediately confirms that the report is under review, runs OpenAI moderation, and posts the result after at least three seconds. A flagged message creates one recorded automatic warning for its author; a clear message receives no warning. At three active warnings, the member is automatically muted; a later warning mentions administrators for review—there is no automatic ban. This requires a valid `OPENAI_API_KEY` in `.env`; if the AI service is unavailable, the report remains in the administrator review queue and no warning is issued.

## Professional panels

Currency displays now use the animated coin from `https://t.me/addemoji/banemojispack` (custom emoji ID `5904274065589281488`), including `/claim`, balances, grants, referrals, and plain-text/HTML currency replies. The published TGS was checked: it has the corrected symbol/background order and sideways turn in a three-second loop. The pack's other, static emoji is not used. Menu descriptions and buttons use the uploaded emoji's standard 💰 fallback because their plain text cannot contain animated custom-emoji entities. The Mini App uses a matching black-and-white vector coin with a 2.5-second sideways turn and 0.5-second pause, respecting reduced-motion preferences. Image panels show a still black-and-white coin. Existing database `points` fields and reward amounts are unchanged.

The bot account's creator must have Telegram Premium or the bot must have an eligible collectible username to send custom emoji. If Telegram rejects the custom-emoji message, the bot retries with 💰 and logs an eligibility notice. Client animation and power-saving settings may also affect playback. Restart the bot and any separately running Mini App service after installing the update. The owner can inspect the published pack metadata with `tools/inspect_coin_pack.py banemojispack --motion`; it prints no bot token and makes no Telegram writes.

`cards.py` creates high-contrast black, white, and graphite dashboard images with layered monochrome marble-wave textures. `/topchatters` uses a first/second/third stage plus two numbered contenders; `/toprefers` and `/streak` use a three-stage rank display. All use polished white, silver-gray, and dark-steel finishes, optional Telegram profile photos, initial-avatar fallbacks, and a highlight for the requesting member. `/chatters` is a dual top-ten board for today and the current month. Daily/monthly chatter tracking begins after this version is first started; all-time counts remain available immediately. This renderer needs Pillow, already included in `requirements.txt`.

`/leaderboard` is an exception to the still-image panels: it uses larger black-and-white coins in a looping animation, turning sideways for 2.5 seconds and pausing for 0.5 seconds. Names, balances, and ranking bars stay still. If Telegram rejects the animation, the bot sends a PNG preview instead. Other image panels remain static.

Verified supporters also receive a star beside their names in all ranking image panels, callback rankings, and Mini App leaderboards. Current profile checks are deduplicated across each displayed board; unreadable or non-matching profiles do not get a star. The badge does not override ranking permissions.

The coin leaderboard uses a compact 1080-pixel layout with 40-pixel member names and balances, reduced header space, and 42-pixel row coins. This improves readability when Telegram scales the panel to a chat preview; expanding the source image alone does not increase its on-screen size. All ten rankings remain on one panel.

## Ranking visibility

Administrators and the owner are excluded from ranking panels by default, even when they have existing activity or balances. In `/permissions`, select an admin or yourself, open Benefits, and enable **Appear in ranking panels** to opt in. This is separate from permission to earn coins or participate in activity. The bot checks live administrator roles and applies exclusions before selecting the top entries and calculating member positions. Chatter, rich-list, referral, streak, callback, and Mini App rankings follow this policy. If roles cannot be verified, ranking rendering fails closed.

## Referral qualification and claim loyalty

New referral joins are pending: they count and award the existing 100-coin referral reward only after three consecutive UTC daily claims plus 30 accepted messages in that same three-day window. Qualification is checked on accepted messages and successful bot/panel/Mini App claims. Reward and qualification are committed together, once. Existing paid referrals are not retroactively reversed.

Daily rewards gain +25 coins from the claim after 14 consecutive days, and +60 total from the claim after 28 consecutive days (+35 more, not another +60). Earned tiers survive short gaps; seven full missed UTC days reset the tier. A gap breaks progress toward a higher consecutive-run tier. The separate verified supporter bonus remains +1 and silent. New non-bot joins receive the public welcome message; designated silent unban-return links remain silent.

## Support program

`#ban4life` can appear anywhere in a longer bio, alongside other words, punctuation, emojis, or line breaks. Matching ignores case and normalizes decorative Unicode/invisible formatting. A different longer tag such as `#ban4lifefake` does not qualify. All bot, ranking, and Mini App verification now uses the same fresh-profile check. Temporary Telegram failures are retried once and never award an unverified bonus. `/supporter` displays separate name/bio checks and distinguishes unavailable profiles from missing requirements.

Members with the exact `@bancmdchat` marker in their Telegram display name and `ban4life` in their bio receive a white star on `/me` and one extra coin on each successful UTC daily claim. `/supporter` checks eligibility and explains setup. The bot rechecks the current profile rather than trusting member-provided text. Unreadable bios do not qualify. The bonus is included silently in the balance, logged separately for accounting, and awarded atomically with the daily claim so repeats cannot earn extra coins. Bot commands, panel claims, and Mini App claims use the same policy. Existing owner/admin reward permissions still apply.

## Service notices

Admins can use `/cleanservice` (or `/cleanservice on`) to clean received service notices and enable automatic cleanup of new join/leave, name/photo-change, pin, and other service notices. `/cleanservice off` pauses it; `/cleanservice status` checks it. Replying to a service notice with `/cleanservice` also attempts to remove that notice. The bot needs Delete Messages permission. It cannot fetch unseen history, delete notices older than Telegram's 48-hour limit, or remove protected creation notices. Ordinary moderation text replies are not service notices. The setting is persistent, group-specific, and included in the owner's admin-permissions panel.

## Quotex & PO resource

Set the optional resource link in `.env` before using `/quotex_po`:

```text
QUOTEX_PO_URL=https://your-resource.example
```

Use an HTTPS address you control. If no link is configured, the bot returns a status panel instead of an unusable button.
