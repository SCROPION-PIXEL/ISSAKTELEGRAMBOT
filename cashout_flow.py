"""Private cashout request UI. Owner reviews and pays manually; no wallet keys."""
import re
import secrets
import time
from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup as Keyboard
from telegram.constants import ChatType, ChatMemberStatus
from telegram.error import TelegramError, BadRequest
from cashout_store import (CashoutError, CASHOUT_METHODS as METHODS, get_cashout, reserve_cashout,
                           mark_cashout_notified, release_undelivered_cashout,
                           review_cashout, list_pending_cashouts, cashout_usd_cents)

LABELS = {"BTC": "BTC", "GRAM": "GRAM", "USDT/BEP20": "USDT / BEP20",
          "USDT/TRC20": "USDT/TRC20", "USDT/TRON20": "USDT/TRC20", "SOL": "SOL",
          "LITECOIN": "Litecoin (LTC)", "USDC/TRC20": "USDC / TRC20",
          "USDT/GRAM": "USDT / GRAM", "BNB": "BNB", "TRON": "TRON"}
SESSION_SECONDS = 30 * 60


class CashoutFlow:
    def __init__(self, path, approved, registered_groups, eligible, owner_check, command_allowed, epochs):
        self.path = path
        self.approved = approved
        self.registered_groups = registered_groups
        self.eligible = eligible
        self.owner_check = owner_check
        self.command_allowed = command_allowed
        self.epochs = epochs

    def session(self, update, context):
        session = (getattr(context, "user_data", None) or {}).get("cashout")
        user = update.effective_user
        if (not session or not user or session['user_id'] != user.id
                or session['expires'] < time.time()
                or self.epochs.get(session['chat_id'], 0) != session['epoch']):
            return None
        return session

    def allows_private_message(self, update, context):
        session = self.session(update, context)
        text = getattr(update.effective_message, "text", "") or ""
        if not session:
            return False
        if text == "/start cashout_" + session['token']:
            return True
        if text.split("@", 1)[0] in {"/cashout", "/cancel"}:
            return True
        return session['stage'] in {"amount", "address"} and not text.startswith("/")

    async def eligible_now(self, chat_id, user_id, context):
        return (self.approved(chat_id)
                and await self.eligible(chat_id, user_id, context, "cashout")
                and await self.member_command_allowed(chat_id, user_id, context))

    async def member_command_allowed(self, chat_id, user_id, context):
        try:
            member = await context.bot.get_chat_member(chat_id, user_id)
        except TelegramError:
            return False
        if member.status in {ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER}:
            return await self.command_allowed(chat_id, user_id, "cashout", context)
        return (member.status not in {ChatMemberStatus.LEFT, ChatMemberStatus.BANNED}
                and getattr(member, 'is_member', True))

    def controls(self, session, buttons):
        rows = [[Button(label, callback_data=f"co:{session['token']}:{action}") for label, action in row] for row in buttons]
        rows.append([Button("Cancel", callback_data=f"co:{session['token']}:cancel")])
        return Keyboard(rows)

    def amount_prompt(self, session):
        return ("CASHOUT · AMOUNT\n\nEnter the number of coins to withdraw.\n"
                "Minimum: 10,000 coins ($40)\nMaximum: 50,000 coins ($200)\n"
                "Rate: 250 coins = $1\n\nCoins are reserved only after you confirm. Owner approval and manual payment are required.")

    async def prompt_amount(self, session, recipient, context):
        session['stage'] = "amount"
        await context.bot.send_message(recipient, self.amount_prompt(session), reply_markup=self.controls(session, [[("10,000", "amount-10000"), ("25,000", "amount-25000"), ("50,000", "amount-50000")]]))

    async def command(self, update, context):
        user, chat = update.effective_user, update.effective_chat
        if not user or not chat:
            return
        active = self.session(update, context)
        if active and active['stage'] in {'submitting', 'submitted'}:
            await update.effective_message.reply_text("Your cashout is being submitted. Please wait for its receipt.")
            return
        if chat.type == ChatType.PRIVATE:
            session = self.session(update, context)
            if session and await self.eligible_now(session['chat_id'], user.id, context):
                await self.prompt_amount(session, user.id, context)
            else:
                await update.effective_message.reply_text("Start /cashout inside your approved group.")
            return
        if chat.type not in {ChatType.GROUP, ChatType.SUPERGROUP} or not await self.eligible_now(chat.id, user.id, context):
            await update.effective_message.reply_text("Cashout is available to eligible members of an approved group. Admin/owner cashout benefits must be enabled in /permissions.")
            return
        session = dict(token=secrets.token_hex(12), user_id=user.id, chat_id=chat.id, group_title=chat.title or "Group", stage="amount", expires=time.time()+SESSION_SECONDS, epoch=self.epochs.get(chat.id, 0))
        context.user_data['cashout'] = session
        try:
            await self.prompt_amount(session, user.id, context)
            await update.effective_message.reply_text("Your cashout panel has been sent privately.")
        except TelegramError:
            username = context.bot.username
            await update.effective_message.reply_text("Open the private cashout panel and press Start to continue. Do not send wallet details in the group.", reply_markup=Keyboard([[Button("Open cashout", url=f"https://t.me/{username}?start=cashout_{session['token']}")]]))

    async def start(self, update, context):
        args = getattr(context, 'args', None)
        if not args or not args[0].startswith("cashout_"):
            return False
        session = self.session(update, context)
        if (not update.effective_chat or update.effective_chat.type != ChatType.PRIVATE or not session
                or args != ["cashout_" + session['token']]
                or not await self.eligible_now(session['chat_id'], update.effective_user.id, context)):
            await update.effective_message.reply_text("This cashout link is expired or belongs to another member. Use /cashout in your group.")
            return True
        if session['stage'] in {'submitting', 'submitted'}:
            await update.effective_message.reply_text("Your cashout is being submitted. Please wait for its receipt.")
            return True
        await self.prompt_amount(session, update.effective_user.id, context)
        return True

    async def set_amount(self, update, context, session, raw):
        if not re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+", raw.strip()):
            await context.bot.send_message(update.effective_user.id, "Enter whole coins, for example 10000 or 10,000.")
            return
        if len(raw.strip()) > 10:
            await context.bot.send_message(update.effective_user.id, "Enter between 10,000 and 50,000 coins.")
            return
        coins = int(raw.replace(",", ""))
        if not 10000 <= coins <= 50000:
            await context.bot.send_message(update.effective_user.id, "Enter between 10,000 and 50,000 coins.")
            return
        # Advisory balance check. Confirmation performs the authoritative atomic check.
        from economy import member_summary
        balance = member_summary(session['chat_id'], session['user_id'])['points']
        if balance < coins:
            await context.bot.send_message(update.effective_user.id, f"Insufficient balance. Available: {balance:,} coins.")
            return
        session.update(coins=coins, stage="method")
        methods = list(METHODS)
        rows = [[(LABELS[key], "method-" + str(index)) for index, key in enumerate(methods[start:start+2], start=start)] for start in range(0, len(methods), 2)]
        await context.bot.send_message(update.effective_user.id, "CASHOUT · PAYMENT METHOD\n\nChoose the asset/network. The owner must verify support for the selected method before payment.", reply_markup=self.controls(session, rows))

    async def private_text(self, update, context):
        session = self.session(update, context)
        if not session or update.effective_chat.type != ChatType.PRIVATE:
            return
        if not await self.eligible_now(session['chat_id'], update.effective_user.id, context):
            context.user_data.pop('cashout', None)
            await update.effective_message.reply_text("Cashout access is no longer available.")
            return
        text = (update.effective_message.text or "").strip()
        if session['stage'] == 'amount':
            await self.set_amount(update, context, session, text)
        elif session['stage'] == 'address':
            if not re.fullmatch(r"[A-Za-z0-9:_\-]{10,160}", text):
                await update.effective_message.reply_text("Send only your public receiving address (10–160 characters). Never send a seed phrase, password, or private key.")
                return
            session.update(address=text, stage='confirm')
            usd = cashout_usd_cents(session['coins']) / 100
            await update.effective_message.reply_text(f"CASHOUT · CHECKOUT\n\nCoins: {session['coins']:,}\nUSD value: ${usd:.2f}\nMethod: {LABELS[session['method']]}\nReceiving address:\n{text}\n\nCheck the address and network carefully. This is a request for owner review, not an automatic transfer. Coins will be reserved when you confirm.", reply_markup=self.controls(session, [[("Confirm request", "confirm")]]))

    def summary(self, request):
        return (f"CASHOUT #{request['id']}\n\nGroup: {request['chat_id']}\nMember: {request['display_name']}"
                + (f" (@{request['username']}{' ★' if request.get('supporter') else ''})" if request.get('username') else " ★" if request.get('supporter') else "")
                + f"\nUser ID: {request['user_id']}\nCoins: {request['coins']:,}\nUSD value: ${request['usd_cents']/100:.2f}\nMethod: {LABELS[request['method']]}\nReceiving address:\n{request['address']}\n\nStatus: {request['status'].upper()}")

    async def verified_summary(self, telegram_bot, request):
        from supporters import verified_supporter
        presentation = dict(request)
        presentation['supporter'] = await verified_supporter(telegram_bot, request['user_id'], request['display_name'])
        return self.summary(presentation)

    def review_buttons(self, request):
        if request['status'] == 'pending':
            return Keyboard([[Button("Approve for manual payment", callback_data=f"co-review:{request['id']}:approve")], [Button("Reject and return coins", callback_data=f"co-review:{request['id']}:reject")]])
        if request['status'] == 'approved':
            return Keyboard([[Button("Mark paid (after sending payment)", callback_data=f"co-review:{request['id']}:paid")], [Button("Cancel and return coins", callback_data=f"co-review:{request['id']}:reject")]])
        return None

    async def callback(self, update, context):
        query, user, chat = update.callback_query, update.effective_user, update.effective_chat
        if not user or not chat or chat.type != ChatType.PRIVATE or chat.id != user.id:
            await query.answer("Use this control only in your private cashout chat.", show_alert=True)
            return
        parts = (query.data or '').split(':')
        session = self.session(update, context)
        if len(parts) != 3 or parts[0] != 'co' or not session or parts[1] != session['token']:
            await query.answer("Cashout session expired. Use /cashout again in your group.", show_alert=True)
            return
        if not await self.eligible_now(session['chat_id'], user.id, context):
            await query.answer("Cashout access is no longer available.", show_alert=True)
            return
        action = parts[2]
        await query.answer()
        if self.session(update, context) is not session:
            return
        if session['stage'] in {'submitting', 'submitted'}:
            return
        if action == 'cancel':
            context.user_data.pop('cashout', None)
            await query.edit_message_text("Cashout cancelled. No coins were reserved.")
            return
        if action.startswith('amount-') and session['stage'] == 'amount':
            await self.set_amount(update, context, session, action[7:])
        elif action.startswith('method-') and session['stage'] == 'method':
            try:
                index = int(action[7:])
                if not 0 <= index < len(METHODS):
                    return
                method = METHODS[index]
            except (ValueError, IndexError):
                return
            session.update(method=method, stage='address')
            await query.edit_message_text(f"CASHOUT · RECEIVING ADDRESS\n\nMethod: {LABELS[method]}\nSend your public receiving address for this asset and network. Never send a seed phrase, password, or private key.\n\nGRAM and USDT/GRAM labels must be checked by the owner; the bot does not validate networks.", reply_markup=self.controls(session, []))
        elif action == 'confirm' and session['stage'] == 'confirm':
            # Claim the draft before any network wait, even with concurrent updates.
            session['stage'] = 'submitting'
            try:
                admins = await context.bot.get_chat_administrators(session['chat_id'])
            except TelegramError:
                session['stage'] = 'confirm'
                await query.edit_message_text("The owner could not be checked. No coins were reserved. Try confirming again.", reply_markup=self.controls(session, [[("Confirm request", "confirm")]]))
                return
            if self.session(update, context) is not session:
                await query.edit_message_text("This cashout session is no longer active. No coins were reserved. Use /cashout again.")
                return
            if not await self.eligible_now(session['chat_id'], user.id, context):
                context.user_data.pop('cashout', None)
                await query.edit_message_text("Cashout access is no longer available. No coins were reserved.")
                return
            if self.session(update, context) is not session or session['stage'] != 'submitting':
                return
            owner = next((member.user for member in admins if member.status == ChatMemberStatus.OWNER), None)
            if not owner:
                context.user_data.pop('cashout', None)
                await query.edit_message_text("The group owner could not be verified. No coins were reserved. Use /cashout again.")
                return
            try:
                request = reserve_cashout(self.path, session['chat_id'], user.id, user.full_name, user.username, session['coins'], session['method'], session['address'], session['token'])
            except CashoutError as error:
                await query.edit_message_text("Cashout could not be submitted: " + str(error) + ". No new coins were reserved.")
                context.user_data.pop('cashout', None)
                return
            # No await between reservation and stage change: duplicate confirmations cannot reserve twice.
            session['stage'] = 'submitted'
            try:
                request = mark_cashout_notified(self.path, request['id'], owner.id)
                await context.bot.send_message(owner.id, (await self.verified_summary(context.bot, request)) + "\n\nCoins are reserved. Verify the asset, network and public address before manual payment. Approval does not send cryptocurrency.", reply_markup=self.review_buttons(request))
            except TelegramError:
                request, refunded = release_undelivered_cashout(self.path, request['id'])
                context.user_data.pop('cashout', None)
                if refunded or request['status'] == 'rejected':
                    await query.edit_message_text("The owner could not receive your request. Your reserved coins were returned. Ask the owner to start the bot privately, then try /cashout again.")
                else:
                    await query.edit_message_text(f"Cashout #{request['id']} is already being processed by the owner. Coins remain reserved for manual payment.")
                return
            context.user_data.pop('cashout', None)
            await query.edit_message_text(f"Cashout request #{request['id']} received.\n{request['coins']:,} coins are reserved.\nAwaiting the owner's approval and manual payment. No payment has been sent yet.")

    async def review(self, update, context):
        query, user, chat = update.callback_query, update.effective_user, update.effective_chat
        parts = (query.data or '').split(':')
        if not user or not chat or chat.type != ChatType.PRIVATE or chat.id != user.id or len(parts) != 3 or parts[0] != 'co-review' or parts[2] not in {'approve', 'reject', 'paid'}:
            await query.answer("Invalid review control.", show_alert=True)
            return
        request = get_cashout(self.path, parts[1])
        if not request or not self.approved(request['chat_id']) or not await self.owner_check(request['chat_id'], user.id, context):
            await query.answer("Only this group's current owner can review this cashout.", show_alert=True)
            return
        try:
            mark_cashout_notified(self.path, request['id'], user.id)
            request, changed = review_cashout(self.path, request['id'], user.id, parts[2])
        except CashoutError as error:
            await query.answer(str(error), show_alert=True)
            return
        await query.answer("Updated" if changed else "Already processed")
        try:
            await query.edit_message_text(await self.verified_summary(context.bot, request), reply_markup=self.review_buttons(request))
        except BadRequest:
            pass
        if changed:
            notice = {'approved': 'Approved by the owner. Your payout is awaiting manual payment; no transfer has been sent by the bot.', 'rejected': 'Rejected/cancelled by the owner. Your reserved coins were returned.', 'paid': 'The owner marked your cashout as paid. The bot does not independently verify blockchain transfers.'}[request['status']]
            try:
                await context.bot.send_message(request['user_id'], f"Cashout #{request['id']}\n\n{notice}")
            except TelegramError:
                await context.bot.send_message(user.id, "The request was updated, but the member could not be notified privately.")

    async def inbox(self, update, context, page=None):
        user, chat = update.effective_user, update.effective_chat
        if not user or not chat:
            return
        if page is None:
            args = getattr(context, 'args', None) or []
            if args and (len(args) != 1 or not args[0].isdigit() or len(args[0]) > 6 or int(args[0]) < 1):
                await update.effective_message.reply_text("Use /cashouts or /cashouts 2 for a specific page.")
                return
            page = int(args[0]) - 1 if args else 0
        groups = [chat.id] if chat.type != ChatType.PRIVATE else self.registered_groups()
        delivered = 0
        owned = False
        pending = []
        for chat_id in groups:
            if not self.approved(chat_id) or not await self.owner_check(chat_id, user.id, context):
                continue
            owned = True
            pending.extend(list_pending_cashouts(self.path, chat_id))
        pending.sort(key=lambda request: (request['created_at'], request['id']))
        pages = max(1, (len(pending) + 19) // 20)
        page = min(max(page, 0), pages - 1)
        for request in pending[page * 20:(page + 1) * 20]:
            request = mark_cashout_notified(self.path, request['id'], user.id)
            try:
                await context.bot.send_message(user.id, await self.verified_summary(context.bot, request), reply_markup=self.review_buttons(request))
            except TelegramError:
                if chat.type != ChatType.PRIVATE:
                    await update.effective_message.reply_text("Owner: open the bot privately, press Start, then use /cashouts again. No request details were shared here.")
                return
            delivered += 1
        if chat.type != ChatType.PRIVATE:
            try:
                await update.effective_message.delete()
            except TelegramError:
                pass
        if not owned:
            await update.effective_message.reply_text("Only the current group owner can use /cashouts.")
        elif delivered == 0:
            try:
                await context.bot.send_message(user.id, "No pending cashouts are available for a group you currently own.")
            except TelegramError:
                await update.effective_message.reply_text("Owner: open the bot privately, press Start, then use /cashouts again.")
        else:
            navigation = []
            if page > 0:
                navigation.append(Button("Previous page", callback_data=f"co-inbox:{user.id}:{page - 1}"))
            if page + 1 < pages:
                navigation.append(Button("Next page", callback_data=f"co-inbox:{user.id}:{page + 1}"))
            await context.bot.send_message(user.id, f"CASHOUT INBOX · Page {page + 1}/{pages}\n{len(pending)} pending or approved requests.\nUse /cashouts again to refresh; /cashouts 2 opens page 2.", reply_markup=Keyboard([navigation]) if navigation else None)

    async def inbox_callback(self, update, context):
        query, user, chat = update.callback_query, update.effective_user, update.effective_chat
        parts = (query.data or '').split(':')
        if (not user or not chat or chat.type != ChatType.PRIVATE or chat.id != user.id
                or len(parts) != 3 or parts[0] != 'co-inbox'
                or parts[1] != str(user.id) or not parts[2].isdigit() or len(parts[2]) > 6):
            await query.answer("Only the owner can use their private inbox controls.", show_alert=True)
            return
        await query.answer()
        await self.inbox(update, context, page=int(parts[2]))

    async def cancel(self, update, context):
        session = self.session(update, context)
        if session and session['stage'] in {'submitting', 'submitted'}:
            await update.effective_message.reply_text("Your request is being submitted. After submission, only the owner can cancel it and return the reserved coins.")
        elif session:
            context.user_data.pop('cashout', None)
            await update.effective_message.reply_text("Cashout cancelled. No coins were reserved.")
