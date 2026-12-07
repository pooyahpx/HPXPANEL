"""Shared helpers for Telegram shop payment + support."""

from __future__ import annotations

from aiogram import Bot
from aiogram.types import Message, User as TgUser
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.crud.admin import list_admins_with_telegram
from app.db.crud.shop import (
    get_enabled_shop_config,
    get_enabled_shop_config_by_admin_username,
    get_or_create_telegram_profile,
    get_owner_admin,
    get_shop_config_by_admin,
    get_telegram_lang,
    has_test_claimed,
    list_enabled_shop_configs,
    mark_join_notified,
    set_preferred_shop_admin,
)
from app.db.models import ShopConfig
from app.models.admin import AdminDetails
from app.telegram.utils.i18n import rich, t

MAX_SHOP_CARDS = 3


async def get_buyer_shop_config(
    db: AsyncSession,
    state=None,
    *,
    telegram_id: int | None = None,
    start_arg: str | None = None,
    require_selection: bool = False,
) -> ShopConfig | None:
    """Resolve which enabled shop a buyer is shopping from (multi-shop aware)."""
    if start_arg:
        raw = start_arg.strip()
        if raw.lower().startswith("ref_") or raw.lower().startswith("ref-"):
            raw = ""
        if raw.lower().startswith("shop_"):
            raw = raw[5:]
        if raw.lower().startswith("seller_"):
            raw = raw[7:]
        if raw:
            by_name = await get_enabled_shop_config_by_admin_username(db, raw)
            if by_name is not None:
                if telegram_id is not None:
                    await set_preferred_shop_admin(db, telegram_id, by_name.admin_id)
                return by_name

    shop_admin_id = None
    if state is not None:
        data = await state.get_data()
        shop_admin_id = data.get("shop_admin_id") or data.get("admin_id")
    if shop_admin_id is None and telegram_id is not None:
        profile = await get_or_create_telegram_profile(db, telegram_id)
        shop_admin_id = profile.preferred_shop_admin_id
    if shop_admin_id is not None:
        cfg = await get_shop_config_by_admin(db, int(shop_admin_id))
        if cfg is not None and cfg.enabled:
            return cfg

    shops = await list_enabled_shop_configs(db)
    if not shops:
        return None
    if len(shops) == 1:
        return shops[0][0]
    if require_selection:
        return None
    # Multiple shops and no selection yet — keep legacy first-enabled fallback for mid-flow.
    return await get_enabled_shop_config(db)


def shop_cards(config: ShopConfig | None) -> list[dict[str, str]]:
    if not config:
        return []
    if config.cards:
        return [{"number": c.get("number", ""), "holder": c.get("holder", "")} for c in config.cards if c.get("number")]
    if config.card_number:
        return [{"number": config.card_number, "holder": config.card_holder or ""}]
    return []


def cards_summary(config: ShopConfig | None, lang: str) -> str:
    cards = shop_cards(config)
    if not cards:
        return "—"
    if len(cards) == 1:
        card = cards[0]
        return f"{card['number']} ({card['holder'] or '—'})"
    return t(lang, "admin_cards_count", count=len(cards))


def test_config_summary(config: ShopConfig | None, lang: str) -> str:
    if not config or not config.test_enabled:
        return t(lang, "no")
    from app.telegram.utils.i18n import format_bytes

    days = t(lang, "days_unlimited") if not config.test_expire_days else str(config.test_expire_days)
    groups = ",".join(str(g) for g in (config.test_group_ids or [])) or "—"
    return rich(
        lang,
        "admin_test_summary",
        data=format_bytes(config.test_data_limit),
        days=days,
        groups=groups,
    )


def custom_config_summary(config: ShopConfig | None, lang: str) -> str:
    if not config or not getattr(config, "custom_enabled", False):
        return t(lang, "no")
    from app.telegram.utils.i18n import format_price

    groups = ",".join(str(g) for g in (config.custom_group_ids or [])) or "—"
    return rich(
        lang,
        "admin_custom_summary",
        gb=format_price(int(config.custom_price_per_gb or 0)),
        day=format_price(int(config.custom_price_per_day or 0)),
        ip=format_price(int(config.custom_price_per_ip or 0)),
        base=int(config.custom_base_ip or 1),
        range_gb=f"{config.custom_min_gb}-{config.custom_max_gb}",
        range_days=f"{config.custom_min_days}-{config.custom_max_days}",
        groups=groups,
    )


_DIGIT_TRANSLATE = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def normalize_group_ids(raw) -> list[int]:
    """Accept JSON lists, comma strings, and Persian digits; return unique int IDs."""
    if not raw:
        return []
    items: list = []
    if isinstance(raw, (list, tuple, set)):
        items = list(raw)
    elif isinstance(raw, str):
        items = [part.strip() for part in raw.replace(";", ",").split(",") if part.strip()]
    else:
        items = [raw]
    ids: list[int] = []
    seen: set[int] = set()
    for item in items:
        if isinstance(item, bool) or item is None:
            continue
        text = str(item).strip().translate(_DIGIT_TRANSLATE)
        try:
            group_id = int(text)
        except ValueError:
            continue
        if group_id > 0 and group_id not in seen:
            seen.add(group_id)
            ids.append(group_id)
    return ids


def safe_error_text(exc: BaseException, limit: int = 180) -> str:
    return str(exc).replace("{", "(").replace("}", ")")[:limit]


async def format_groups_hint(db: AsyncSession) -> str:
    from app.db.crud.group import get_groups_simple
    from app.models.group import GroupSimpleListQuery

    rows, _ = await get_groups_simple(db, GroupSimpleListQuery(all=True, limit=50))
    if not rows:
        return "—"
    return "\n".join(f"{gid}: {str(name).replace('{', '(').replace('}', ')')}" for gid, name in rows[:30])


async def buyer_show_test_button(db: AsyncSession, telegram_id: int, config: ShopConfig | None) -> bool:
    if not config or not config.test_enabled:
        return False
    if not normalize_group_ids(config.test_group_ids):
        return False
    return not await has_test_claimed(db, telegram_id)


def welcome_note_preview(note: str | None, lang: str) -> str:
    if not note:
        return t(lang, "welcome_default_hint")
    preview = note.replace("\n", " ")[:40]
    return preview + ("…" if len(note) > 40 else "")


def shop_home_text(lang: str, config: ShopConfig | None) -> str:
    if config and config.welcome_note:
        return config.welcome_note
    return rich(lang, "shop_home")


def buyer_usage_line(lang: str, user) -> str:
    """One block of the buyer's usage screen (used/total/remaining/expiry)."""
    from datetime import UTC, datetime

    from app.telegram.utils.shared import readable_size

    used_traffic = int(user.used_traffic or 0)
    data_limit = int(user.data_limit or 0)

    if data_limit > 0:
        remaining_bytes = max(data_limit - used_traffic, 0)
        limit_label = readable_size(data_limit)
        remaining_label = readable_size(remaining_bytes) if remaining_bytes else "0"
    else:
        limit_label = t(lang, "usage_unlimited")
        remaining_label = t(lang, "usage_unlimited")

    expire = getattr(user, "expire", None)
    if expire is not None:
        expire_at = expire if expire.tzinfo else expire.replace(tzinfo=UTC)
        expire_label = expire_at.strftime("%Y-%m-%d")
        days_left = max((expire_at - datetime.now(UTC)).days, 0)
        days_label = t(lang, "usage_days_left", days=days_left)
    else:
        expire_label = t(lang, "usage_no_expire")
        days_label = t(lang, "usage_no_expire")

    status = getattr(user, "status", None)
    status_value = getattr(status, "value", status)
    status_label = t(lang, f"usage_status_{status_value}")

    return rich(
        lang,
        "usage_row",
        username=user.username,
        status=status_label,
        limit=limit_label,
        used=readable_size(used_traffic) if used_traffic else "0",
        remaining=remaining_label,
        expire=expire_label,
        days=days_label,
    )


def card_note_preview(note: str | None, lang: str) -> str:
    if not note:
        return "—"
    preview = note.replace("\n", " ")[:40]
    return preview + ("…" if len(note) > 40 else "")


def card_photos_count(config: ShopConfig | None) -> int:
    if not config or not config.card_photos:
        return 0
    return len(config.card_photos)


def parse_optional_limit(raw: str) -> int | None:
    value = raw.strip().lower()
    if value in ("", "-", "none", "نامحدود", "unlimited"):
        return None
    limit = int(value.replace(",", "").replace("٬", ""))
    if limit < 0:
        raise ValueError("negative limit")
    return limit


def build_pay_card_section(lang: str, config: ShopConfig) -> str:
    cards = shop_cards(config)
    if not cards:
        text = t(lang, "pay_no_card")
    elif len(cards) == 1:
        card = cards[0]
        text = rich(
            lang,
            "pay_card",
            card=card["number"],
            holder=card["holder"] or "—",
        )
    else:
        lines = [t(lang, "pay_cards_header")]
        for index, card in enumerate(cards, start=1):
            lines.append(
                rich(
                    lang,
                    "pay_card_item",
                    index=index,
                    card=card["number"],
                    holder=card["holder"] or "—",
                )
            )
        lines.append(t(lang, "pay_cards_footer"))
        text = "\n".join(lines)
    if config.card_note:
        text += f"\n\n{config.card_note}"
    return text


async def send_card_photos(bot: Bot, chat_id: int, config: ShopConfig) -> None:
    photos = list(config.card_photos or [])
    for file_id in photos:
        try:
            await bot.send_photo(chat_id, photo=file_id)
        except Exception:
            pass


async def notify_shop_admin_support(
    *,
    bot: Bot,
    admin_telegram_id: int,
    admin_lang: str,
    buyer_telegram_id: int,
    buyer_label: str,
    message: Message,
    allow_reply: bool = True,
) -> None:
    from app.telegram.keyboards.shop import SupportReplyKeyboard

    header = rich(
        admin_lang,
        "support_from_user",
        buyer=buyer_label,
        id=buyer_telegram_id,
    )
    markup = SupportReplyKeyboard(admin_lang, buyer_telegram_id).as_markup() if allow_reply else None
    if message.photo:
        caption = header
        if message.caption:
            caption += f"\n\n{message.caption}"
        await bot.send_photo(
            chat_id=admin_telegram_id,
            photo=message.photo[-1].file_id,
            caption=caption,
            reply_markup=markup,
        )
    elif message.text:
        await bot.send_message(
            chat_id=admin_telegram_id,
            text=f"{header}\n\n{message.text}",
            reply_markup=markup,
        )
    else:
        await bot.send_message(chat_id=admin_telegram_id, text=header, reply_markup=markup)


async def notify_all_admins_support(
    db: AsyncSession,
    *,
    bot: Bot,
    buyer_telegram_id: int,
    buyer_label: str,
    message: Message | None = None,
    text: str | None = None,
) -> None:
    """Forward a buyer support message to every panel admin linked to Telegram."""
    from app.db.crud.shop import get_support_ticket
    from app.telegram.keyboards.shop import SupportReplyKeyboard

    ticket = await get_support_ticket(db, buyer_telegram_id)
    allow_reply = ticket is not None and ticket.status == "open" and ticket.handler_admin_id is None
    body = (text or "").strip()
    notified_ids: set[int] = set()
    for panel_admin in await list_admins_with_telegram(db):
        chat_id = panel_admin.telegram_id
        if chat_id is None or chat_id in notified_ids or chat_id == buyer_telegram_id:
            continue
        admin_lang = (await get_telegram_lang(db, chat_id)) or "fa"
        try:
            if message is not None:
                await notify_shop_admin_support(
                    bot=bot,
                    admin_telegram_id=chat_id,
                    admin_lang=admin_lang,
                    buyer_telegram_id=buyer_telegram_id,
                    buyer_label=buyer_label,
                    message=message,
                    allow_reply=allow_reply,
                )
            else:
                header = rich(
                    admin_lang,
                    "support_from_user",
                    buyer=buyer_label,
                    id=buyer_telegram_id,
                )
                markup = SupportReplyKeyboard(admin_lang, buyer_telegram_id).as_markup() if allow_reply else None
                payload = f"{header}\n\n{body}" if body else header
                await bot.send_message(chat_id=chat_id, text=payload, reply_markup=markup)
            notified_ids.add(chat_id)
        except Exception:
            pass


async def notify_all_admins_order(
    db: AsyncSession,
    *,
    bot: Bot,
    buyer_telegram_id: int,
    shop_admin_id: int,
    order_id: int,
    buyer_label: str,
    plan_name: str,
    price: str,
    file_id: str,
    reply_markup_factory,
    renewal: bool = False,
) -> None:
    """Notify every linked panel admin about a new shop order."""
    notified_ids: set[int] = set()
    for panel_admin in await list_admins_with_telegram(db):
        chat_id = panel_admin.telegram_id
        if chat_id is None or chat_id in notified_ids or chat_id == buyer_telegram_id:
            continue
        admin_lang = (await get_telegram_lang(db, chat_id)) or "fa"
        caption = t(
            admin_lang,
            "admin_new_renewal" if renewal else "admin_new_order",
            id=order_id,
            buyer=buyer_label,
            plan=plan_name,
            price=price,
        )
        markup = reply_markup_factory(admin_lang) if panel_admin.id == shop_admin_id else None
        try:
            await bot.send_photo(
                chat_id=chat_id,
                photo=file_id,
                caption=caption,
                reply_markup=markup,
            )
            notified_ids.add(chat_id)
        except Exception:
            pass


def _buyer_label(user: TgUser) -> tuple[str, str]:
    name = (user.full_name or "").strip() or "—"
    username = f"@{user.username}" if user.username else "—"
    return name, username


async def notify_admins_user_joined(db: AsyncSession, bot: Bot | None, user: TgUser) -> None:
    if bot is None:
        return
    if not await mark_join_notified(db, user.id):
        return

    name, username = _buyer_label(user)
    notified_ids: set[int] = set()
    for panel_admin in await list_admins_with_telegram(db):
        chat_id = panel_admin.telegram_id
        if chat_id is None or chat_id in notified_ids or chat_id == user.id:
            continue
        admin_lang = (await get_telegram_lang(db, chat_id)) or "fa"
        text = rich(
            admin_lang,
            "admin_user_joined",
            name=name,
            username=username,
            id=user.id,
        )
        try:
            await bot.send_message(chat_id, text)
            notified_ids.add(chat_id)
        except Exception:
            pass


async def notify_owner_order_approved(
    *,
    db: AsyncSession,
    bot: Bot | None,
    approver: AdminDetails,
    order_id: int,
    buyer_label: str,
    plan_name: str,
    username: str,
    renewal: bool = False,
) -> None:
    if bot is None or approver.is_owner:
        return
    owner = await get_owner_admin(db)
    if owner is None or not owner.telegram_id or owner.telegram_id == approver.telegram_id:
        return
    owner_lang = (await get_telegram_lang(db, owner.telegram_id)) or "fa"
    key = "admin_order_renewed_by_other" if renewal else "admin_order_approved_by_other"
    text = rich(
        owner_lang,
        key,
        id=order_id,
        admin=approver.username,
        buyer=buyer_label,
        plan=plan_name,
        username=username,
    )
    try:
        await bot.send_message(owner.telegram_id, text)
    except Exception:
        pass


async def notify_admins_support_claimed(
    db: AsyncSession,
    *,
    bot: Bot | None,
    buyer_telegram_id: int,
    handler: AdminDetails,
) -> None:
    if bot is None:
        return
    notified_ids: set[int] = set()
    for panel_admin in await list_admins_with_telegram(db):
        chat_id = panel_admin.telegram_id
        if chat_id is None or chat_id in notified_ids or chat_id == buyer_telegram_id:
            continue
        if panel_admin.id == handler.id:
            continue
        admin_lang = (await get_telegram_lang(db, chat_id)) or "fa"
        text = rich(
            admin_lang,
            "support_claimed_by_other",
            admin=handler.username,
            id=buyer_telegram_id,
        )
        try:
            await bot.send_message(chat_id, text)
            notified_ids.add(chat_id)
        except Exception:
            pass


async def notify_admins_support_closed(
    db: AsyncSession,
    *,
    bot: Bot | None,
    buyer_telegram_id: int,
    handler: AdminDetails,
) -> None:
    if bot is None:
        return
    notified_ids: set[int] = set()
    for panel_admin in await list_admins_with_telegram(db):
        chat_id = panel_admin.telegram_id
        if chat_id is None or chat_id in notified_ids or chat_id == buyer_telegram_id:
            continue
        if panel_admin.id == handler.id:
            continue
        admin_lang = (await get_telegram_lang(db, chat_id)) or "fa"
        text = rich(
            admin_lang,
            "support_closed_by_other",
            admin=handler.username,
            id=buyer_telegram_id,
        )
        try:
            await bot.send_message(chat_id, text)
            notified_ids.add(chat_id)
        except Exception:
            pass


async def notify_owner_user_created(
    *,
    db: AsyncSession,
    bot: Bot | None,
    creator: AdminDetails,
    username: str,
    groups: str,
    data_limit: int | None,
    expire,
) -> None:
    if bot is None or creator.is_owner:
        return
    owner = await get_owner_admin(db)
    if owner is None or not owner.telegram_id:
        return
    from app.telegram.utils.i18n import format_bytes, t

    owner_lang = (await get_telegram_lang(db, owner.telegram_id)) or "fa"
    data_str = format_bytes(data_limit) if data_limit else t(owner_lang, "limit_unlimited")
    if expire:
        expire_str = expire.strftime("%Y-%m-%d %H:%M")
    else:
        expire_str = t(owner_lang, "days_unlimited")
    text = rich(
        owner_lang,
        "owner_log_user_created",
        admin=creator.username,
        username=username,
        groups=groups or "—",
        data=data_str,
        expire=expire_str,
    )
    try:
        await bot.send_message(owner.telegram_id, text)
    except Exception:
        pass


async def notify_owner_test_claimed(
    *,
    db: AsyncSession,
    bot: Bot | None,
    buyer_telegram_id: int,
    buyer_label: str,
    username: str,
    subscription_url: str,
    data_limit: int | None,
    expire,
) -> None:
    """Notify panel owner when a buyer claims a free test config."""
    if bot is None:
        return
    owner = await get_owner_admin(db)
    if owner is None or not owner.telegram_id:
        return
    if int(owner.telegram_id) == int(buyer_telegram_id):
        return
    from app.telegram.utils.i18n import format_bytes, t

    owner_lang = (await get_telegram_lang(db, owner.telegram_id)) or "fa"
    data_str = format_bytes(data_limit) if data_limit else t(owner_lang, "limit_unlimited")
    if expire:
        expire_str = expire.strftime("%Y-%m-%d %H:%M")
    else:
        expire_str = t(owner_lang, "days_unlimited")
    text = rich(
        owner_lang,
        "owner_log_test_claimed",
        buyer=buyer_label or str(buyer_telegram_id),
        telegram_id=buyer_telegram_id,
        username=username,
        data=data_str,
        expire=expire_str,
        url=subscription_url,
    )
    try:
        await bot.send_message(owner.telegram_id, text)
    except Exception:
        pass


async def notify_admin_create_budget_charged(
    *,
    db: AsyncSession,
    bot: Bot | None,
    admin: AdminDetails,
    username: str,
    gb: int,
    days: int,
    amount: int,
    remaining: int,
    telegram_id: int | None = None,
    pricing_mode: str = "linear",
) -> None:
    """Notify the creating admin that create-budget was deducted."""
    if bot is None or amount <= 0:
        return
    chat_id = telegram_id or admin.telegram_id
    if not chat_id:
        return
    lang = (await get_telegram_lang(db, chat_id)) or "fa"
    mode_label = t(lang, "budget_mode_tier") if pricing_mode == "tier" else t(lang, "budget_mode_linear")
    text = rich(
        lang,
        "admin_create_budget_charged",
        username=username,
        gb=gb,
        days=days,
        amount=f"{amount:,}",
        remaining=f"{remaining:,}",
        mode=mode_label,
    )
    try:
        await bot.send_message(chat_id, text)
    except Exception:
        pass


async def notify_owner_create_budget_charged(
    *,
    db: AsyncSession,
    bot: Bot | None,
    creator: AdminDetails,
    username: str,
    gb: int,
    days: int,
    amount: int,
    remaining: int,
    pricing_mode: str = "linear",
) -> None:
    """Notify panel owner when an admin's create-budget is charged."""
    if bot is None or amount <= 0 or creator.is_owner:
        return
    owner = await get_owner_admin(db)
    if owner is None or not owner.telegram_id:
        return
    if creator.telegram_id and int(owner.telegram_id) == int(creator.telegram_id):
        return
    lang = (await get_telegram_lang(db, owner.telegram_id)) or "fa"
    mode_label = t(lang, "budget_mode_tier") if pricing_mode == "tier" else t(lang, "budget_mode_linear")
    text = rich(
        lang,
        "owner_create_budget_charged",
        admin=creator.username,
        username=username,
        gb=gb,
        days=days,
        amount=f"{amount:,}",
        remaining=f"{remaining:,}",
        mode=mode_label,
    )
    try:
        await bot.send_message(owner.telegram_id, text)
    except Exception:
        pass


async def start_checkout(event, db, state, lang: str, *, summary_text: str) -> None:
    """Show payment method picker (with discount code action) then continue to the chosen gateway."""
    from aiogram import types

    from app.db.crud.shop import get_enabled_shop_config
    from app.shop.payments import GATEWAY_CARD, enabled_gateways
    from app.telegram.keyboards.shop import ShopPayMethodKeyboard
    from app.telegram.utils import forms
    from app.telegram.utils.i18n import format_price, rich
    from app.telegram.utils.shop_helpers import get_buyer_shop_config

    config = await get_buyer_shop_config(db, state)
    if not config:
        config = await get_enabled_shop_config(db)
    if not config:
        target = event.message if isinstance(event, types.CallbackQuery) else event
        await target.answer(t(lang, "shop_disabled"))
        return
    gateways = enabled_gateways(config)
    if not gateways:
        gateways = [GATEWAY_CARD]
    data = await state.get_data()
    original = data.get("original_price_toman")
    quoted = data.get("quoted_price_toman")
    if original is None and quoted is not None:
        await state.update_data(original_price_toman=int(quoted))
        original = int(quoted)
    discount_code = data.get("discount_code")
    discount_amount = int(data.get("discount_amount_toman") or 0)
    text = summary_text
    if discount_code and discount_amount > 0:
        text += "\n\n" + rich(
            lang,
            "discount_applied",
            code=discount_code,
            amount=format_price(discount_amount),
            price=format_price(int(quoted or 0)),
        )
    await state.update_data(pay_gateways=gateways, lang=lang, checkout_summary=summary_text)
    await state.set_state(forms.ShopBuy.choose_pay_method)
    text = text + "\n\n" + t(lang, "choose_pay_method")
    markup = ShopPayMethodKeyboard(lang, gateways, has_discount=bool(discount_code)).as_markup()
    if isinstance(event, types.CallbackQuery):
        try:
            await event.message.edit_text(text, reply_markup=markup)
        except Exception:
            await event.message.answer(text, reply_markup=markup)
        await event.answer()
    else:
        await event.answer(text, reply_markup=markup)


async def continue_card_checkout(event, state, lang: str, config, summary_text: str) -> None:
    from aiogram import types

    from app.telegram.utils import forms
    from app.telegram.utils.shared import add_to_messages_to_delete

    text = summary_text + build_pay_card_section(lang, config)
    await state.set_state(forms.ShopBuy.waiting_receipt)
    await state.update_data(payment_method="card")
    if isinstance(event, types.CallbackQuery):
        try:
            await event.message.edit_text(text)
        except Exception:
            await event.message.answer(text)
        chat_id = event.from_user.id
        tip_target = event.message
        await event.answer()
    else:
        await event.answer(text)
        chat_id = event.from_user.id
        tip_target = event
    from app.telegram import get_bot

    bot = get_bot()
    if bot:
        await send_card_photos(bot, chat_id, config)
    tip = await tip_target.answer(t(lang, "send_receipt"))
    await add_to_messages_to_delete(state, tip)


async def continue_online_checkout(event, db, state, lang: str, config, gateway: str, summary_text: str) -> None:
    from aiogram import types

    from app.db.crud.shop import create_shop_order, update_shop_order_payment
    from app.shop.payments import PaymentGatewayError, create_payment

    data = await state.get_data()
    admin_id = data.get("admin_id") or config.admin_id
    plan_id = data.get("plan_id")
    amount = int(data.get("quoted_price_toman") or 0)
    if amount <= 0:
        msg = t(lang, "payment_create_failed")
        if isinstance(event, types.CallbackQuery):
            await event.answer(msg, show_alert=True)
        else:
            await event.answer(msg)
        return
    user = event.from_user
    try:
        order = await create_shop_order(
            db,
            plan_id=plan_id,
            admin_id=admin_id,
            buyer_telegram_id=user.id,
            buyer_username=user.username,
            receipt_file_id=None,
            order_kind=data.get("order_kind") or "purchase",
            renew_user_id=int(data["renew_user_id"]) if data.get("renew_user_id") else None,
            requested_username=data.get("requested_username"),
            custom_data_gb=data.get("custom_data_gb"),
            custom_expire_days=data.get("custom_expire_days"),
            custom_ip_limit=data.get("custom_ip_limit"),
            quoted_price_toman=amount,
            is_custom=bool(data.get("is_custom")),
            payment_method=gateway,
            payment_paid=False,
            discount_code=data.get("discount_code"),
            discount_amount_toman=data.get("discount_amount_toman"),
            original_price_toman=data.get("original_price_toman"),
        )
        result = await create_payment(
            config,
            gateway=gateway,
            order_id=order.id,
            amount_toman=amount,
            description=f"HPXPANEL shop order #{order.id}",
        )
        await update_shop_order_payment(db, order, payment_ref=result.payment_ref, payment_url=result.payment_url)
    except PaymentGatewayError as exc:
        msg = (t(lang, "payment_create_failed") + f"\n{exc}")[:200]
        if isinstance(event, types.CallbackQuery):
            await event.answer(msg, show_alert=True)
        else:
            await event.answer(msg)
        return
    except Exception:
        msg = t(lang, "payment_create_failed")
        if isinstance(event, types.CallbackQuery):
            await event.answer(msg, show_alert=True)
        else:
            await event.answer(msg)
        return

    text = summary_text + "\n\n" + t(lang, "pay_online_link", gateway=gateway, url=result.payment_url, id=order.id)
    await state.clear()
    if isinstance(event, types.CallbackQuery):
        try:
            await event.message.edit_text(text)
        except Exception:
            await event.message.answer(text)
        await event.answer()
    else:
        await event.answer(text)


async def continue_wallet_checkout(event, db, state, lang: str, config, summary_text: str) -> None:
    """Pay from buyer wallet balance and auto-approve the order."""
    from aiogram import types

    from app.db.crud.shop import create_shop_order, update_shop_order_payment
    from app.db.crud.shop_wallet import debit_wallet, get_or_create_wallet
    from app.db.models import ShopOrderStatus
    from app.operation import OperatorType
    from app.operation.shop import ShopOperation
    from app.telegram.utils.i18n import format_price

    data = await state.get_data()
    admin_id = int(data.get("admin_id") or config.admin_id)
    buyer_id = event.from_user.id
    amount = int(data.get("quoted_price_toman") or 0)
    if amount <= 0 and data.get("plan_id"):
        from app.db.crud.shop import get_shop_plan

        plan = await get_shop_plan(db, int(data["plan_id"]))
        if plan is not None:
            amount = int(plan.price_toman or 0)
    wallet = await get_or_create_wallet(db, admin_id, buyer_id)
    if int(wallet.balance_toman or 0) < amount:
        msg = t(
            lang,
            "wallet_insufficient",
            balance=format_price(int(wallet.balance_toman or 0)),
            price=format_price(amount),
        )
        if isinstance(event, types.CallbackQuery):
            await event.answer(msg, show_alert=True)
        else:
            await event.answer(msg)
        return

    plan_id = data.get("plan_id")
    order = await create_shop_order(
        db,
        plan_id=int(plan_id) if plan_id else None,
        admin_id=admin_id,
        buyer_telegram_id=buyer_id,
        buyer_username=getattr(event.from_user, "username", None),
        order_kind=data.get("order_kind") or "purchase",
        renew_user_id=int(data["renew_user_id"]) if data.get("renew_user_id") else None,
        requested_username=data.get("requested_username"),
        custom_data_gb=data.get("custom_data_gb"),
        custom_expire_days=data.get("custom_expire_days"),
        custom_ip_limit=data.get("custom_ip_limit"),
        quoted_price_toman=amount,
        is_custom=bool(data.get("is_custom")),
        payment_method="wallet",
        payment_paid=False,
        discount_code=data.get("discount_code"),
        discount_amount_toman=data.get("discount_amount_toman"),
        original_price_toman=data.get("original_price_toman"),
    )
    try:
        await debit_wallet(
            db,
            admin_id=admin_id,
            buyer_telegram_id=buyer_id,
            amount_toman=amount,
            kind="purchase",
            note=f"order #{order.id}",
            order_id=order.id,
        )
    except ValueError:
        await update_shop_order_payment(db, order, payment_paid=False)
        from app.db.crud.shop import update_order_status

        await update_order_status(db, order, ShopOrderStatus.rejected, note="insufficient wallet")
        msg = t(
            lang,
            "wallet_insufficient",
            balance=format_price(int(wallet.balance_toman or 0)),
            price=format_price(amount),
        )
        if isinstance(event, types.CallbackQuery):
            await event.answer(msg, show_alert=True)
        else:
            await event.answer(msg)
        return

    await update_shop_order_payment(db, order, payment_paid=True, payment_ref=f"wallet-{order.id}")
    shop_op = ShopOperation(OperatorType.TELEGRAM)
    result = await shop_op.fulfill_paid_order(db, order.id)
    await state.clear()
    if result is None:
        text = t(lang, "wallet_paid_pending", id=order.id, price=format_price(amount))
    else:
        text = t(
            lang,
            "wallet_paid_ok",
            id=order.id,
            username=result.username,
            price=format_price(amount),
        )
        if result.subscription_url:
            text += f"\n🔗 {result.subscription_url}"
    text = f"{summary_text}\n\n{text}" if summary_text else text
    if isinstance(event, types.CallbackQuery):
        try:
            await event.message.edit_text(text)
        except Exception:
            await event.message.answer(text)
        await event.answer()
    else:
        await event.answer(text)
