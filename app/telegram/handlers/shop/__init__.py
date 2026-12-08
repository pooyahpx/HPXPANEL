from html import escape

from aiogram import F, Router, types
from aiogram.enums import ButtonStyle
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.crud.shop import (
    create_shop_order,
    get_shop_plan,
    get_telegram_lang,
    has_test_claimed,
    list_active_plans,
    list_buyer_accounts,
    list_buyer_orders,
    list_buyer_renewable_accounts,
    list_enabled_shop_configs,
    mark_test_claimed,
    set_preferred_shop_admin,
    set_telegram_lang,
)
from app.db.models import ShopOrderStatus, UserStatus
from app.models.admin import AdminDetails
from app.models.user import UserCreate
from app.models.validators import UserValidator
from app.operation import OperatorType
from app.operation.user import UserOperation
from app.telegram.keyboards.shop import (
    LangKeyboard,
    ShopAction,
    ShopActiveConfigsKeyboard,
    ShopBackKeyboard,
    ShopHomeKeyboard,
    ShopIpKeyboard,
    ShopKeyboard,
    ShopKeyboardCallback,
    ShopOrderAdminKeyboard,
    ShopPlansKeyboard,
    ShopRenewAccountsKeyboard,
    ShopRenewPlansKeyboard,
    ShopUsernameKeyboard,
)
from app.telegram.middlewares.force_join import ForceJoinMiddleware
from app.telegram.utils import forms
from app.telegram.utils.i18n import buyer_plan_label, format_bytes, format_price, rich, t
from app.telegram.utils.shop_helpers import (
    buyer_show_test_button,
    buyer_usage_line,
    continue_card_checkout,
    continue_online_checkout,
    get_buyer_shop_config,
    normalize_group_ids,
    notify_admins_user_joined,
    notify_all_admins_order,
    notify_all_admins_support,
    notify_owner_test_claimed,
    safe_error_text,
    shop_home_text,
    start_checkout,
)
from app.utils.shop_quote import quote_custom_purchase, validate_custom_bounds

user_operator = UserOperation(OperatorType.TELEGRAM)

router = Router(name="shop")
router.message.middleware(ForceJoinMiddleware())
router.callback_query.middleware(ForceJoinMiddleware())


async def _lang(db: AsyncSession, telegram_id: int) -> str:
    return (await get_telegram_lang(db, telegram_id)) or "fa"


def _shop_home_text(lang: str, config) -> str:
    return shop_home_text(lang, config)


async def _home_markup(db: AsyncSession, lang: str, telegram_id: int, config):
    from app.settings import telegram_settings

    show_test = await buyer_show_test_button(db, telegram_id, config)
    settings = await telegram_settings()
    mini_url = None
    if settings.mini_app_login and (settings.mini_app_web_url or "").startswith("https://"):
        mini_url = settings.mini_app_web_url
    return ShopHomeKeyboard(
        lang,
        show_test=show_test,
        show_wallet=bool(getattr(config, "wallet_enabled", False)),
        show_referral=bool(getattr(config, "referral_enabled", False)),
        show_tutorial=bool(getattr(config, "tutorial_enabled", False)),
        show_server_status=bool(
            getattr(config, "server_status_enabled", False) and getattr(config, "server_status_group_id", None)
        ),
        mini_app_url=mini_url,
    ).as_markup()


async def _maybe_attach_referral(db: AsyncSession, telegram_id: int | None, start_arg: str | None) -> None:
    if not telegram_id or not start_arg:
        return
    raw = start_arg.strip()
    code = None
    lower = raw.lower()
    if lower.startswith(("ref_", "ref-")):
        code = raw[4:]
    if not code:
        return
    from app.db.crud.shop_wallet import attach_referrer, get_profile_by_referral_code

    referrer = await get_profile_by_referral_code(db, code)
    if referrer is None:
        return
    await attach_referrer(db, telegram_id, int(referrer.telegram_id))


async def render_shop_home(
    message: types.Message,
    db: AsyncSession,
    lang: str,
    state: FSMContext | None = None,
    *,
    start_arg: str | None = None,
):
    telegram_id = message.from_user.id if message.from_user else None
    await _maybe_attach_referral(db, telegram_id, start_arg)
    if state is not None and start_arg:
        cfg = await get_buyer_shop_config(
            db, state, telegram_id=telegram_id, start_arg=start_arg, require_selection=False
        )
        if cfg is not None:
            await state.update_data(shop_admin_id=cfg.admin_id, admin_id=cfg.admin_id)
            if telegram_id is not None:
                await set_preferred_shop_admin(db, telegram_id, cfg.admin_id)

    shops = await list_enabled_shop_configs(db)
    selected = await get_buyer_shop_config(
        db, state, telegram_id=telegram_id, start_arg=start_arg, require_selection=False
    )
    if not shops:
        await message.answer(t(lang, "shop_disabled"), reply_markup=ShopHomeKeyboard(lang).as_markup())
        return

    config = selected or shops[0][0]
    if state is not None:
        await state.update_data(shop_admin_id=config.admin_id, admin_id=config.admin_id)
    if telegram_id is not None:
        await set_preferred_shop_admin(db, telegram_id, config.admin_id)
    if not config.enabled:
        await message.answer(t(lang, "shop_disabled"), reply_markup=ShopHomeKeyboard(lang).as_markup())
        return
    markup = await _home_markup(db, lang, message.chat.id, config)
    await message.answer(_shop_home_text(lang, config), reply_markup=markup)


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.pick_seller == F.action))
async def pick_shop_seller(
    event: types.CallbackQuery,
    callback_data: ShopKeyboardCallback,
    db: AsyncSession,
    state: FSMContext,
):
    lang = await get_telegram_lang(db, event.from_user.id) or "fa"
    admin_id = int(callback_data.plan_id or 0)
    await state.update_data(shop_admin_id=admin_id, admin_id=admin_id)
    await set_preferred_shop_admin(db, event.from_user.id, admin_id)
    await event.answer()
    try:
        await event.message.delete()
    except TelegramBadRequest:
        pass
    await render_shop_home(event.message, db, lang, state)


@router.callback_query(LangKeyboard.Callback.filter())
async def set_language(
    event: types.CallbackQuery,
    callback_data: LangKeyboard.Callback,
    db: AsyncSession,
    admin: AdminDetails | None,
    state: FSMContext,
):
    lang = callback_data.code if callback_data.code in ("fa", "en") else "fa"
    await set_telegram_lang(db, event.from_user.id, lang)
    await event.answer(t(lang, "lang_set"))
    try:
        await event.message.delete()
    except TelegramBadRequest:
        pass
    from app.db.crud.admin import build_admin_details, claim_owner_telegram_id
    from app.telegram.handlers.base import open_main_menu

    if admin is None:
        claimed = await claim_owner_telegram_id(db, event.from_user.id, force=False)
        if claimed is not None:
            admin = build_admin_details(claimed, include_loaded_metrics=True)
            await event.message.answer(t(lang, "owner_claimed"))

    if admin is None and event.from_user:
        from app.telegram import get_bot

        bot = get_bot()
        await notify_admins_user_joined(db, bot, event.from_user)

    await open_main_menu(event.message, db, admin, lang)


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.lang == F.action))
async def change_language(event: types.CallbackQuery, db: AsyncSession):
    lang = await _lang(db, event.from_user.id)
    await event.message.edit_text(t(lang, "choose_lang"), reply_markup=LangKeyboard().as_markup())
    await event.answer()


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.plans == F.action))
async def shop_plans(
    event: types.CallbackQuery,
    db: AsyncSession,
    state: FSMContext,
):
    lang = await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    if not config or not config.enabled:
        await event.message.edit_text(t(lang, "shop_disabled"), reply_markup=ShopHomeKeyboard(lang).as_markup())
        await event.answer()
        return
    plans = await list_active_plans(db, config.admin_id)
    custom_ok = bool(config.custom_enabled) and bool(normalize_group_ids(config.custom_group_ids))
    text = rich(lang, "shop_plans_prompt")
    if not plans and not custom_ok:
        text += f"\n\n{t(lang, 'shop_empty')}"
    await event.message.edit_text(
        text,
        reply_markup=ShopPlansKeyboard(lang, plans, custom_enabled=custom_ok).as_markup(),
    )
    await event.answer()


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.tariffs == F.action))
async def shop_tariffs(event: types.CallbackQuery, db: AsyncSession, state: FSMContext):
    lang = await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    if not config or not config.enabled:
        await event.answer(t(lang, "shop_disabled"), show_alert=True)
        return
    plans = await list_active_plans(db, config.admin_id)
    if not plans:
        text = t(lang, "shop_empty")
    else:
        emojis = ("🟢", "🔵", "🟠", "🟣", "🟡")
        lines = [rich(lang, "tariffs_header"), ""]
        for index, plan in enumerate(plans):
            days = t(lang, "days_unlimited") if not plan.expire_days else str(plan.expire_days)
            data = format_bytes(plan.data_limit) if plan.data_limit else t(lang, "days_unlimited")
            lines.append(
                rich(
                    lang,
                    "tariff_row",
                    emoji=emojis[index % len(emojis)],
                    name=buyer_plan_label(plan.name),
                    data=data,
                    days=days,
                    price=format_price(plan.price_toman),
                )
            )
            lines.append("")
        text = "\n".join(lines).rstrip()
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    kb = InlineKeyboardBuilder()
    kb.button(
        text=t(lang, "btn_back"),
        callback_data=ShopKeyboardCallback(action=ShopAction.home),
        style=ButtonStyle.PRIMARY,
    )
    kb.adjust(1)
    try:
        await event.message.edit_text(text, reply_markup=kb.as_markup())
    except TelegramBadRequest:
        await event.message.answer(text, reply_markup=kb.as_markup())
    await event.answer()


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.wallet == F.action))
async def shop_wallet(event: types.CallbackQuery, db: AsyncSession, state: FSMContext):
    lang = await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    if not config or not config.enabled or not getattr(config, "wallet_enabled", False):
        await event.answer(t(lang, "wallet_disabled"), show_alert=True)
        return
    from app.db.crud.shop_wallet import get_or_create_wallet

    wallet = await get_or_create_wallet(db, config.admin_id, event.from_user.id)
    text = t(lang, "wallet_balance", balance=format_price(int(wallet.balance_toman or 0)))
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "btn_back"), callback_data=ShopKeyboardCallback(action=ShopAction.home))
    kb.adjust(1)
    try:
        await event.message.edit_text(text, reply_markup=kb.as_markup())
    except TelegramBadRequest:
        await event.message.answer(text, reply_markup=kb.as_markup())
    await event.answer()


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.referral == F.action))
async def shop_referral(event: types.CallbackQuery, db: AsyncSession, state: FSMContext):
    lang = await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    if not config or not config.enabled or not getattr(config, "referral_enabled", False):
        await event.answer(t(lang, "referral_disabled"), show_alert=True)
        return
    from app.db.crud.shop_wallet import ensure_referral_code
    from app.telegram import get_bot

    code = await ensure_referral_code(db, event.from_user.id)
    bot = get_bot()
    username = None
    if bot:
        try:
            me = await bot.get_me()
            username = me.username
        except Exception:
            username = None
    link = f"https://t.me/{username}?start=ref_{code}" if username else f"ref_{code}"
    reward_parts = []
    toman = int(getattr(config, "referral_reward_toman", 0) or 0)
    gb = float(getattr(config, "referral_reward_data_gb", 0) or 0)
    if toman:
        reward_parts.append(t(lang, "referral_reward_toman", amount=format_price(toman)))
    if gb > 0:
        if gb < 1:
            mb = round(gb * 1024)
            reward_parts.append(t(lang, "referral_reward_mb", mb=mb))
        else:
            gb_label = int(gb) if float(gb).is_integer() else gb
            reward_parts.append(t(lang, "referral_reward_gb", gb=gb_label))
    reward = " · ".join(reward_parts) if reward_parts else t(lang, "referral_reward_none")
    text = rich(lang, "referral_info", link=link, code=code, reward=reward)
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "btn_back"), callback_data=ShopKeyboardCallback(action=ShopAction.home))
    kb.adjust(1)
    try:
        await event.message.edit_text(text, reply_markup=kb.as_markup())
    except TelegramBadRequest:
        await event.message.answer(text, reply_markup=kb.as_markup())
    await event.answer()


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.server_status == F.action))
async def shop_server_status(event: types.CallbackQuery, db: AsyncSession, state: FSMContext):
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    from app.telegram.utils.server_status import load_server_status

    lang = await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    if (
        not config
        or not config.enabled
        or not getattr(config, "server_status_enabled", False)
        or not getattr(config, "server_status_group_id", None)
    ):
        await event.answer(t(lang, "server_status_off"), show_alert=True)
        return
    view = await load_server_status(db, int(config.server_status_group_id))
    # Buyers only see Host remarks — never raw Pulse tunnel names (andishe, pulse_…).
    host_rows = view.host_rows if view else []
    if not host_rows:
        text = t(lang, "server_status_empty")
    else:
        lines = [rich(lang, "server_status_title"), ""]
        for remark, status in host_rows:
            lines.append(f"{escape(remark)} — {t(lang, f'server_status_{status}')}")
        text = "\n".join(lines)
    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "btn_back"), callback_data=ShopKeyboardCallback(action=ShopAction.home))
    kb.adjust(1)
    try:
        await event.message.edit_text(text, reply_markup=kb.as_markup())
    except TelegramBadRequest:
        await event.message.answer(text, reply_markup=kb.as_markup())
    await event.answer()


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.check_join == F.action))
async def shop_check_join(
    event: types.CallbackQuery,
    db: AsyncSession,
    state: FSMContext,
    admin: AdminDetails | None,
):
    """Re-check channel membership after the buyer taps «I've joined»."""
    from app.telegram import get_bot
    from app.telegram.handlers.base import open_main_menu
    from app.telegram.utils.force_join import user_passes_force_join

    lang = await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    if not await user_passes_force_join(get_bot(), config, event.from_user.id):
        await event.answer(t(lang, "force_join_still"), show_alert=True)
        return
    await event.answer(t(lang, "force_join_ok"))
    if config is not None:
        await state.update_data(shop_admin_id=config.admin_id, admin_id=config.admin_id)
    try:
        await event.message.delete()
    except TelegramBadRequest:
        pass
    await open_main_menu(event.message, db, admin, lang, state=state)


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.tutorial == F.action))
async def shop_tutorial(event: types.CallbackQuery, db: AsyncSession, state: FSMContext):
    lang = await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    if not config or not config.enabled or not getattr(config, "tutorial_enabled", False):
        await event.answer(t(lang, "tutorial_disabled"), show_alert=True)
        return
    body = (getattr(config, "tutorial_text", None) or "").strip() or t(lang, "tutorial_empty")
    url = (getattr(config, "tutorial_url", None) or "").strip()
    text = body
    if url:
        text = f"{text}\n\n🔗 {url}"
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    kb = InlineKeyboardBuilder()
    if url:
        kb.button(text=t(lang, "btn_open_tutorial"), url=url)
    kb.button(text=t(lang, "btn_back"), callback_data=ShopKeyboardCallback(action=ShopAction.home))
    kb.adjust(1)
    try:
        await event.message.edit_text(text, reply_markup=kb.as_markup())
    except TelegramBadRequest:
        await event.message.answer(text, reply_markup=kb.as_markup())
    await event.answer()


async def _start_username_choice(event: types.CallbackQuery, state: FSMContext, lang: str, data: dict):
    await state.set_state(forms.ShopBuy.choose_username)
    await state.update_data(**data, lang=lang)
    await event.message.edit_text(
        t(lang, "ask_username_mode"),
        reply_markup=ShopUsernameKeyboard(lang).as_markup(),
    )
    await event.answer()


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.buy == F.action))
async def buy_plan(
    event: types.CallbackQuery, callback_data: ShopKeyboard.Callback, db: AsyncSession, state: FSMContext
):
    lang = await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    plan = await get_shop_plan(db, callback_data.plan_id)
    if not config or not config.enabled or not plan or not plan.is_active:
        await event.answer(t(lang, "shop_disabled"), show_alert=True)
        return
    await _start_username_choice(
        event,
        state,
        lang,
        {
            "plan_id": plan.id,
            "admin_id": config.admin_id,
            "order_kind": "purchase",
            "renew_user_id": None,
            "is_custom": False,
        },
    )


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.custom == F.action))
async def buy_custom(event: types.CallbackQuery, db: AsyncSession, state: FSMContext):
    lang = await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    groups = normalize_group_ids(config.custom_group_ids) if config else []
    if not config or not config.enabled or not config.custom_enabled or not groups:
        await event.answer(t(lang, "custom_not_ready"), show_alert=True)
        return
    await _start_username_choice(
        event,
        state,
        lang,
        {
            "plan_id": None,
            "admin_id": config.admin_id,
            "order_kind": "purchase",
            "renew_user_id": None,
            "is_custom": True,
        },
    )


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.username_random == F.action))
async def username_random(event: types.CallbackQuery, db: AsyncSession, state: FSMContext):
    lang = await _lang(db, event.from_user.id)
    await state.update_data(requested_username=None, username_label=t(lang, "btn_username_random"))
    await _after_username_chosen(event, db, state, lang)


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.username_custom == F.action))
async def username_custom_prompt(event: types.CallbackQuery, state: FSMContext, db: AsyncSession):
    lang = await _lang(db, event.from_user.id)
    await state.set_state(forms.ShopBuy.waiting_custom_username)
    await event.message.edit_text(t(lang, "ask_custom_username"))
    await event.answer()


@router.message(forms.ShopBuy.waiting_custom_username)
async def username_custom_value(event: types.Message, db: AsyncSession, state: FSMContext):
    data = await state.get_data()
    lang = data.get("lang") or await _lang(db, event.from_user.id)
    raw = (event.text or "").strip()
    try:
        username = UserValidator.validate_username(raw)
    except ValueError:
        await event.answer(t(lang, "invalid_username"))
        return
    await state.update_data(requested_username=username, username_label=username)
    # Fake callback-like path via message
    await _continue_after_username_message(event, db, state, lang)


async def _after_username_chosen(event: types.CallbackQuery, db: AsyncSession, state: FSMContext, lang: str):
    data = await state.get_data()
    if data.get("is_custom"):
        config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
        if not config:
            await event.answer(t(lang, "shop_disabled"), show_alert=True)
            return
        await state.set_state(forms.ShopBuy.waiting_gb)
        await event.message.edit_text(t(lang, "ask_custom_gb", min=config.custom_min_gb, max=config.custom_max_gb))
        await event.answer()
        return
    await _show_fixed_pay(event, db, state, lang)


async def _continue_after_username_message(event: types.Message, db: AsyncSession, state: FSMContext, lang: str):
    data = await state.get_data()
    if data.get("is_custom"):
        config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
        if not config:
            await event.answer(t(lang, "shop_disabled"))
            return
        await state.set_state(forms.ShopBuy.waiting_gb)
        await event.answer(t(lang, "ask_custom_gb", min=config.custom_min_gb, max=config.custom_max_gb))
        return
    await _show_fixed_pay_message(event, db, state, lang)


async def _show_fixed_pay(event: types.CallbackQuery, db: AsyncSession, state: FSMContext, lang: str):
    data = await state.get_data()
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    plan = await get_shop_plan(db, data.get("plan_id")) if data.get("plan_id") else None
    if not config or not plan:
        await event.answer(t(lang, "shop_disabled"), show_alert=True)
        return
    days = t(lang, "days_unlimited") if not plan.expire_days else str(plan.expire_days)
    username_label = data.get("username_label") or t(lang, "btn_username_random")
    text = rich(
        lang,
        "pay_title",
        name=buyer_plan_label(plan.name),
        data=format_bytes(plan.data_limit),
        days=days,
        price=format_price(plan.price_toman),
    )
    text += t(lang, "fixed_pay_username", username=username_label)
    await state.update_data(
        quoted_price_toman=int(plan.price_toman or 0),
        custom_data_gb=None,
        custom_expire_days=None,
        custom_ip_limit=plan.ip_limit,
        admin_id=config.admin_id,
    )
    await start_checkout(event, db, state, lang, summary_text=text)


async def _show_fixed_pay_message(event: types.Message, db: AsyncSession, state: FSMContext, lang: str):
    data = await state.get_data()
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    plan = await get_shop_plan(db, data.get("plan_id")) if data.get("plan_id") else None
    if not config or not plan:
        await event.answer(t(lang, "shop_disabled"))
        return
    days = t(lang, "days_unlimited") if not plan.expire_days else str(plan.expire_days)
    username_label = data.get("username_label") or t(lang, "btn_username_random")
    text = rich(
        lang,
        "pay_title",
        name=buyer_plan_label(plan.name),
        data=format_bytes(plan.data_limit),
        days=days,
        price=format_price(plan.price_toman),
    )
    text += t(lang, "fixed_pay_username", username=username_label)
    await state.update_data(
        quoted_price_toman=int(plan.price_toman or 0),
        custom_data_gb=None,
        custom_expire_days=None,
        custom_ip_limit=plan.ip_limit,
        admin_id=config.admin_id,
    )
    await start_checkout(event, db, state, lang, summary_text=text)


@router.message(forms.ShopBuy.waiting_gb)
async def custom_gb(event: types.Message, db: AsyncSession, state: FSMContext):
    data = await state.get_data()
    lang = data.get("lang") or await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    if not config:
        await event.answer(t(lang, "shop_disabled"))
        return
    try:
        gb = int((event.text or "").strip())
        validate_custom_bounds(
            gb=gb,
            days=config.custom_min_days,
            ip_limit=config.custom_base_ip,
            min_gb=config.custom_min_gb,
            max_gb=config.custom_max_gb,
            min_days=config.custom_min_days,
            max_days=config.custom_max_days,
            base_ip=config.custom_base_ip,
        )
    except ValueError, TypeError:
        await event.answer(t(lang, "ask_custom_gb", min=config.custom_min_gb, max=config.custom_max_gb))
        return
    await state.update_data(custom_data_gb=gb)
    await state.set_state(forms.ShopBuy.waiting_days)
    await event.answer(t(lang, "ask_custom_days", min=config.custom_min_days, max=config.custom_max_days))


@router.message(forms.ShopBuy.waiting_days)
async def custom_days(event: types.Message, db: AsyncSession, state: FSMContext):
    data = await state.get_data()
    lang = data.get("lang") or await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    if not config:
        await event.answer(t(lang, "shop_disabled"))
        return
    gb = int(data.get("custom_data_gb") or 0)
    try:
        days = int((event.text or "").strip())
        validate_custom_bounds(
            gb=gb,
            days=days,
            ip_limit=config.custom_base_ip,
            min_gb=config.custom_min_gb,
            max_gb=config.custom_max_gb,
            min_days=config.custom_min_days,
            max_days=config.custom_max_days,
            base_ip=config.custom_base_ip,
        )
    except ValueError, TypeError:
        await event.answer(t(lang, "ask_custom_days", min=config.custom_min_days, max=config.custom_max_days))
        return
    await state.update_data(custom_expire_days=days)
    await state.set_state(forms.ShopBuy.waiting_ip)
    await event.answer(
        t(lang, "ask_custom_ip", base=config.custom_base_ip),
        reply_markup=ShopIpKeyboard(lang, config.custom_base_ip).as_markup(),
    )


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.ip_base == F.action))
async def custom_ip_base(event: types.CallbackQuery, db: AsyncSession, state: FSMContext):
    data = await state.get_data()
    lang = data.get("lang") or await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    if not config:
        await event.answer(t(lang, "shop_disabled"), show_alert=True)
        return
    await state.update_data(custom_ip_limit=int(config.custom_base_ip or 1))
    await _show_custom_pay(event, db, state, lang, config)
    await event.answer()


@router.message(forms.ShopBuy.waiting_ip)
async def custom_ip_value(event: types.Message, db: AsyncSession, state: FSMContext):
    data = await state.get_data()
    lang = data.get("lang") or await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    if not config:
        await event.answer(t(lang, "shop_disabled"))
        return
    gb = int(data.get("custom_data_gb") or 0)
    days = int(data.get("custom_expire_days") or 0)
    try:
        ip_limit = int((event.text or "").strip())
        validate_custom_bounds(
            gb=gb,
            days=days,
            ip_limit=ip_limit,
            min_gb=config.custom_min_gb,
            max_gb=config.custom_max_gb,
            min_days=config.custom_min_days,
            max_days=config.custom_max_days,
            base_ip=config.custom_base_ip,
        )
    except ValueError, TypeError:
        await event.answer(
            t(lang, "ask_custom_ip", base=config.custom_base_ip),
            reply_markup=ShopIpKeyboard(lang, config.custom_base_ip).as_markup(),
        )
        return
    await state.update_data(custom_ip_limit=ip_limit)
    # Show pay via message path
    quote = quote_custom_purchase(
        gb=gb,
        days=days,
        ip_limit=ip_limit,
        price_per_gb=config.custom_price_per_gb,
        price_per_day=config.custom_price_per_day,
        price_per_ip=config.custom_price_per_ip,
        base_ip=config.custom_base_ip,
    )
    username_label = data.get("username_label") or t(lang, "btn_username_random")
    text = rich(
        lang,
        "custom_pay_title",
        gb=gb,
        days=days,
        ip=ip_limit,
        username=username_label,
        price=format_price(quote.amount),
    )
    await state.update_data(quoted_price_toman=quote.amount, admin_id=config.admin_id)
    await start_checkout(event, db, state, lang, summary_text=text)


async def _show_custom_pay(event: types.CallbackQuery, db: AsyncSession, state: FSMContext, lang: str, config):
    data = await state.get_data()
    gb = int(data.get("custom_data_gb") or 0)
    days = int(data.get("custom_expire_days") or 0)
    ip_limit = int(data.get("custom_ip_limit") or config.custom_base_ip or 1)
    quote = quote_custom_purchase(
        gb=gb,
        days=days,
        ip_limit=ip_limit,
        price_per_gb=config.custom_price_per_gb,
        price_per_day=config.custom_price_per_day,
        price_per_ip=config.custom_price_per_ip,
        base_ip=config.custom_base_ip,
    )
    username_label = data.get("username_label") or t(lang, "btn_username_random")
    text = rich(
        lang,
        "custom_pay_title",
        gb=gb,
        days=days,
        ip=ip_limit,
        username=username_label,
        price=format_price(quote.amount),
    )
    await state.update_data(quoted_price_toman=quote.amount, admin_id=config.admin_id)
    await start_checkout(event, db, state, lang, summary_text=text)


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.home == F.action))
async def shop_home(
    event: types.CallbackQuery,
    db: AsyncSession,
    state: FSMContext,
):
    lang = await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    if not config or not config.enabled:
        await event.message.edit_text(t(lang, "shop_disabled"), reply_markup=ShopHomeKeyboard(lang).as_markup())
        await event.answer()
        return
    markup = await _home_markup(db, lang, event.from_user.id, config)
    await event.message.edit_text(_shop_home_text(lang, config), reply_markup=markup)
    await event.answer()


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.test == F.action))
async def claim_test_config(
    event: types.CallbackQuery,
    db: AsyncSession,
    admin: AdminDetails | None,
    state: FSMContext,
):
    lang = await _lang(db, event.from_user.id)
    await event.answer()

    async def _fail(key: str, **kwargs):
        await event.message.answer(t(lang, key, **kwargs))

    if admin is not None:
        await _fail("test_admin_blocked")
        return

    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    group_ids = normalize_group_ids(config.test_group_ids if config else None)
    if not config or not config.enabled or not config.test_enabled or not group_ids:
        await _fail("test_disabled")
        return
    if await has_test_claimed(db, event.from_user.id):
        await _fail("test_already_claimed")
        return

    import secrets
    from datetime import UTC, datetime as dt, timedelta as td

    from app.db.crud.admin import build_admin_details, get_admin_by_id

    try:
        db_admin = await get_admin_by_id(db, config.admin_id, load_users=False, load_usage_logs=False)
        if not db_admin:
            await _fail("test_disabled")
            return
        admin_details = build_admin_details(db_admin, include_loaded_metrics=False)

        username = f"t{event.from_user.id}x{secrets.token_hex(2)}"
        expire = None
        if config.test_expire_days and config.test_expire_days > 0:
            expire = dt.now(UTC) + td(days=config.test_expire_days)

        data_limit = config.test_data_limit if config.test_data_limit and config.test_data_limit > 0 else None
        new_user = UserCreate(
            username=username,
            status=UserStatus.active,
            data_limit=data_limit,
            expire=expire,
            group_ids=group_ids,
            note="shop test config",
        )
        user = await user_operator.create_user(db, new_user, admin_details, skip_role_limits=True)
    except Exception as exc:
        await _fail("test_create_failed", error=safe_error_text(exc))
        return

    await mark_test_claimed(db, event.from_user.id)
    markup = await _home_markup(db, lang, event.from_user.id, config)
    text = rich(
        lang,
        "test_claim_ok",
        username=user.username,
        url=user.subscription_url,
    )
    try:
        await event.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest:
        await event.message.answer(text, reply_markup=markup)

    from app.telegram import get_bot

    bot = get_bot()
    if bot:
        try:
            from app.telegram.utils.qr import subscription_qr_file

            await bot.send_photo(event.from_user.id, subscription_qr_file(user.subscription_url, user.username))
        except Exception:
            pass
        from app.telegram.utils.sub_delivery import record_sub_delivery

        await record_sub_delivery(
            db,
            user_id=user.id,
            buyer_telegram_id=event.from_user.id,
            source_type="test",
            source_id=None,
            panel_username=user.username,
        )
        buyer = event.from_user
        buyer_name = (buyer.full_name or "").strip() if buyer else ""
        buyer_uname = f"@{buyer.username}" if buyer and buyer.username else ""
        buyer_label = " · ".join(part for part in (buyer_name, buyer_uname) if part) or str(event.from_user.id)
        await notify_owner_test_claimed(
            db=db,
            bot=bot,
            buyer_telegram_id=event.from_user.id,
            buyer_label=buyer_label,
            username=user.username,
            subscription_url=user.subscription_url or "",
            data_limit=user.data_limit,
            expire=user.expire,
        )


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.my_orders == F.action))
async def my_orders(
    event: types.CallbackQuery,
    db: AsyncSession,
    state: FSMContext,
):
    lang = await _lang(db, event.from_user.id)
    orders = await list_buyer_orders(db, event.from_user.id)
    if not orders:
        text = t(lang, "my_orders") + "\n\n—"
    else:
        lines = [t(lang, "my_orders"), ""]
        for order in orders:
            plan = await get_shop_plan(db, order.plan_id) if order.plan_id else None
            status_key = {
                ShopOrderStatus.pending: "status_pending",
                ShopOrderStatus.approved: "status_approved",
                ShopOrderStatus.rejected: "status_rejected",
            }[order.status]
            plan_label = plan.name if plan else ("Custom" if getattr(order, "is_custom", False) else "?")
            price_val = (
                order.quoted_price_toman
                if getattr(order, "quoted_price_toman", None) is not None
                else (plan.price_toman if plan else 0)
            )
            lines.append(
                t(
                    lang,
                    "order_row",
                    id=order.id,
                    plan=plan_label,
                    status=t(lang, status_key),
                    price=format_price(price_val or 0),
                )
            )
        text = "\n".join(lines)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    await event.message.edit_text(text, reply_markup=await _home_markup(db, lang, event.from_user.id, config))
    await event.answer()


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.usage == F.action))
async def buyer_usage(
    event: types.CallbackQuery,
    db: AsyncSession,
    state: FSMContext,
):
    """Show remaining traffic of the buyer's accounts without opening the subscription."""
    lang = await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    if not config or not config.enabled:
        await event.message.edit_text(t(lang, "shop_disabled"), reply_markup=ShopHomeKeyboard(lang).as_markup())
        await event.answer()
        return

    accounts = await list_buyer_accounts(db, buyer_telegram_id=event.from_user.id)
    if not accounts:
        text = t(lang, "usage_empty")
    else:
        blocks = [rich(lang, "usage_home")]
        blocks.extend(buyer_usage_line(lang, account) for account in accounts)
        text = "\n\n".join(blocks)

    try:
        await event.message.edit_text(text, reply_markup=ShopBackKeyboard(lang).as_markup())
    except TelegramBadRequest:
        await event.message.answer(text, reply_markup=ShopBackKeyboard(lang).as_markup())
    await event.answer()


def _is_active_buyer_account(user) -> bool:
    return getattr(user, "status", None) in (UserStatus.active, UserStatus.on_hold)


async def _deliver_buyer_config(db: AsyncSession, message: types.Message, lang: str, db_user) -> None:
    """Send subscription link, QR code, and connection links for an active buyer account."""
    from aiogram.types import BufferedInputFile

    from app.db.crud.user import get_user_by_id
    from app.models.settings import ConfigFormat
    from app.operation.subscription import SubscriptionOperation
    from app.telegram.utils.qr import subscription_qr_file

    loaded = await get_user_by_id(
        db, int(db_user.id), load_admin=True, load_next_plan=False, load_usage_logs=False
    )
    if loaded is None:
        return

    validated = await user_operator.validate_user(loaded, include_subscription_url=True)
    sub_url = (validated.subscription_url or "").strip()

    if sub_url:
        text = rich(lang, "my_configs_delivered", username=loaded.username, url=sub_url)
        await message.answer(text)
        try:
            await message.answer_photo(subscription_qr_file(sub_url, loaded.username))
        except Exception:
            pass

    try:
        subscription_operator = SubscriptionOperation(OperatorType.TELEGRAM)
        user_with_inbounds = await subscription_operator.validated_user(loaded)
        links, _ = await subscription_operator.fetch_config(user_with_inbounds, ConfigFormat.links)
        if isinstance(links, bytes):
            links = links.decode("utf-8", "ignore")
        links = str(links or "").strip()
        if links:
            header = rich(lang, "configs_header")
            body = f"{header}\n<pre>{escape(links)}</pre>"
            if len(body) <= 4085:
                await message.answer(body)
            else:
                await message.answer_document(
                    BufferedInputFile(links.encode("utf-8"), f"{loaded.username}-configs.txt"),
                    caption=header,
                )
    except Exception:
        pass


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.my_configs == F.action))
async def buyer_my_configs(
    event: types.CallbackQuery,
    db: AsyncSession,
    state: FSMContext,
):
    """Let the buyer re-receive their active config(s)."""
    lang = await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    if not config or not config.enabled:
        await event.message.edit_text(t(lang, "shop_disabled"), reply_markup=ShopHomeKeyboard(lang).as_markup())
        await event.answer()
        return

    accounts = await list_buyer_accounts(db, buyer_telegram_id=event.from_user.id)
    active_accounts = [account for account in accounts if _is_active_buyer_account(account)]
    if not active_accounts:
        try:
            await event.message.edit_text(t(lang, "my_configs_empty"), reply_markup=ShopBackKeyboard(lang).as_markup())
        except TelegramBadRequest:
            await event.message.answer(t(lang, "my_configs_empty"), reply_markup=ShopBackKeyboard(lang).as_markup())
        await event.answer()
        return

    if len(active_accounts) == 1:
        await _deliver_buyer_config(db, event.message, lang, active_accounts[0])
        await event.answer(t(lang, "my_configs_sent_alert"))
        return

    text = rich(lang, "my_configs_home")
    markup = ShopActiveConfigsKeyboard(lang, active_accounts).as_markup()
    try:
        await event.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest:
        await event.message.answer(text, reply_markup=markup)
    await event.answer()


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.resend_config == F.action))
async def buyer_resend_config(
    event: types.CallbackQuery,
    callback_data: ShopKeyboard.Callback,
    db: AsyncSession,
    state: FSMContext,
):
    """Resend a specific active config chosen by the buyer."""
    lang = await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    if not config or not config.enabled:
        await event.message.edit_text(t(lang, "shop_disabled"), reply_markup=ShopHomeKeyboard(lang).as_markup())
        await event.answer()
        return

    accounts = await list_buyer_accounts(db, buyer_telegram_id=event.from_user.id)
    target = next(
        (account for account in accounts if int(account.id) == int(callback_data.user_id) and _is_active_buyer_account(account)),
        None,
    )
    if target is None:
        await event.answer(t(lang, "my_configs_not_active"), show_alert=True)
        return

    await _deliver_buyer_config(db, event.message, lang, target)
    await event.answer(t(lang, "my_configs_sent_alert"))


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.renew == F.action))
async def renew_home(
    event: types.CallbackQuery,
    db: AsyncSession,
    state: FSMContext,
):
    lang = await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    if not config or not config.enabled:
        await event.message.edit_text(t(lang, "shop_disabled"), reply_markup=ShopHomeKeyboard(lang).as_markup())
        await event.answer()
        return
    accounts = await list_buyer_renewable_accounts(db, buyer_telegram_id=event.from_user.id, admin_id=config.admin_id)
    if not accounts:
        await event.message.edit_text(
            t(lang, "renew_empty"),
            reply_markup=await _home_markup(db, lang, event.from_user.id, config),
        )
        await event.answer()
        return
    await event.message.edit_text(
        rich(lang, "renew_pick_account"),
        reply_markup=ShopRenewAccountsKeyboard(lang, accounts).as_markup(),
    )
    await event.answer()


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.renew_pick == F.action))
async def renew_pick_account(
    event: types.CallbackQuery,
    callback_data: ShopKeyboard.Callback,
    db: AsyncSession,
    state: FSMContext,
):
    lang = await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    if not config or not config.enabled or not callback_data.user_id:
        await event.answer(t(lang, "shop_disabled"), show_alert=True)
        return
    accounts = await list_buyer_renewable_accounts(db, buyer_telegram_id=event.from_user.id, admin_id=config.admin_id)
    if not any(int(user.id) == int(callback_data.user_id) for user, _ in accounts):
        await event.answer(t(lang, "renew_invalid"), show_alert=True)
        return
    plans = await list_active_plans(db, config.admin_id)
    text = rich(lang, "renew_pick_plan")
    if not plans:
        text += f"\n\n{t(lang, 'shop_empty')}"
    await event.message.edit_text(
        text,
        reply_markup=ShopRenewPlansKeyboard(lang, plans, user_id=int(callback_data.user_id)).as_markup(),
    )
    await event.answer()


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.renew_buy == F.action))
async def renew_buy_plan(
    event: types.CallbackQuery, callback_data: ShopKeyboard.Callback, db: AsyncSession, state: FSMContext
):
    lang = await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    plan = await get_shop_plan(db, callback_data.plan_id)
    if not config or not config.enabled or not plan or not plan.is_active or not callback_data.user_id:
        await event.answer(t(lang, "shop_disabled"), show_alert=True)
        return

    accounts = await list_buyer_renewable_accounts(db, buyer_telegram_id=event.from_user.id, admin_id=config.admin_id)
    target = next((user for user, _ in accounts if int(user.id) == int(callback_data.user_id)), None)
    if target is None:
        await event.answer(t(lang, "renew_invalid"), show_alert=True)
        return

    days = t(lang, "days_unlimited") if not plan.expire_days else str(plan.expire_days)
    text = rich(
        lang,
        "renew_pay_title",
        username=target.username,
        name=buyer_plan_label(plan.name),
        data=format_bytes(plan.data_limit),
        days=days,
        price=format_price(plan.price_toman),
    )
    await state.update_data(
        plan_id=plan.id,
        admin_id=config.admin_id,
        lang=lang,
        order_kind="renewal",
        renew_user_id=int(target.id),
        quoted_price_toman=int(plan.price_toman or 0),
    )
    await start_checkout(event, db, state, lang, summary_text=text)


@router.callback_query(ShopKeyboard.Callback.filter(ShopAction.support == F.action))
async def support_start(event: types.CallbackQuery, db: AsyncSession, state: FSMContext):
    lang = await _lang(db, event.from_user.id)
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    if not config or not config.enabled:
        await event.answer(t(lang, "shop_disabled"), show_alert=True)
        return
    await state.set_state(forms.ShopSupport.waiting_message)
    await state.update_data(admin_id=config.admin_id, lang=lang)
    await event.message.edit_text(
        t(lang, "support_prompt"), reply_markup=await _home_markup(db, lang, event.from_user.id, config)
    )
    await event.answer()


@router.message(forms.ShopSupport.waiting_message, F.text | F.photo)
async def support_message(event: types.Message, db: AsyncSession, state: FSMContext):
    data = await state.get_data()
    lang = data.get("lang") or await _lang(db, event.from_user.id)
    admin_id = data.get("admin_id")
    if not admin_id:
        await state.clear()
        await event.answer(t(lang, "shop_disabled"))
        return

    from app.telegram import get_bot

    bot = get_bot()
    buyer = event.from_user.username or str(event.from_user.id)
    from app.db.crud.shop import open_support_ticket

    await open_support_ticket(db, event.from_user.id)
    if bot:
        try:
            await notify_all_admins_support(
                db,
                bot=bot,
                buyer_telegram_id=event.from_user.id,
                buyer_label=buyer,
                message=event,
            )
        except Exception:
            pass

    await state.clear()
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    markup = await _home_markup(db, lang, event.from_user.id, config) if config else ShopHomeKeyboard(lang).as_markup()
    await event.answer(t(lang, "support_sent"), reply_markup=markup)


@router.message(forms.ShopSupport.waiting_message)
async def support_invalid(event: types.Message, state: FSMContext, db: AsyncSession):
    data = await state.get_data()
    lang = data.get("lang") or await _lang(db, event.from_user.id)
    await event.answer(t(lang, "support_prompt"))


@router.callback_query(ShopKeyboardCallback.filter(ShopAction.pay_method == F.action))
async def choose_pay_method(
    event: types.CallbackQuery, callback_data: ShopKeyboardCallback, db: AsyncSession, state: FSMContext
):
    data = await state.get_data()
    lang = data.get("lang") or await _lang(db, event.from_user.id)
    gateways = list(data.get("pay_gateways") or [])
    index = int(callback_data.plan_id or 0)
    if index < 0 or index >= len(gateways):
        await event.answer(t(lang, "payment_create_failed"), show_alert=True)
        return
    gateway = gateways[index]
    config = await get_buyer_shop_config(db, state, telegram_id=event.from_user.id)
    if not config:
        await event.answer(t(lang, "shop_disabled"), show_alert=True)
        return
    summary = data.get("checkout_summary") or ""
    if gateway == "card":
        await continue_card_checkout(event, state, lang, config, summary)
        return
    if gateway == "wallet":
        from app.telegram.utils.shop_helpers import continue_wallet_checkout

        await continue_wallet_checkout(event, db, state, lang, config, summary)
        return
    await continue_online_checkout(event, db, state, lang, config, gateway, summary)


@router.callback_query(ShopKeyboardCallback.filter(ShopAction.apply_discount == F.action))
async def ask_discount_code(event: types.CallbackQuery, db: AsyncSession, state: FSMContext):
    data = await state.get_data()
    lang = data.get("lang") or await _lang(db, event.from_user.id)
    await state.set_state(forms.ShopBuy.waiting_discount_code)
    try:
        await event.message.edit_text(t(lang, "ask_discount_code"))
    except TelegramBadRequest:
        await event.message.answer(t(lang, "ask_discount_code"))
    await event.answer()


@router.callback_query(ShopKeyboardCallback.filter(ShopAction.clear_discount == F.action))
async def clear_discount_code(event: types.CallbackQuery, db: AsyncSession, state: FSMContext):
    data = await state.get_data()
    lang = data.get("lang") or await _lang(db, event.from_user.id)
    original = int(data.get("original_price_toman") or data.get("quoted_price_toman") or 0)
    await state.update_data(
        quoted_price_toman=original,
        discount_code=None,
        discount_amount_toman=None,
    )
    summary = data.get("checkout_summary") or ""
    await start_checkout(event, db, state, lang, summary_text=summary)


@router.message(forms.ShopBuy.waiting_discount_code)
async def apply_discount_code_message(event: types.Message, db: AsyncSession, state: FSMContext):
    from app.db.crud.shop import redeem_shop_discount_code

    data = await state.get_data()
    lang = data.get("lang") or await _lang(db, event.from_user.id)
    code = (event.text or "").strip()
    admin_id = data.get("admin_id")
    original = int(data.get("original_price_toman") or data.get("quoted_price_toman") or 0)
    if not admin_id or original <= 0:
        await event.answer(t(lang, "shop_disabled"))
        return
    try:
        row, final, discount = await redeem_shop_discount_code(
            db, admin_id=int(admin_id), code=code, original_toman=original
        )
    except ValueError as exc:
        key = {
            "expired": "discount_expired",
            "exhausted": "discount_exhausted",
        }.get(str(exc), "discount_invalid")
        await event.answer(t(lang, key))
        return
    await state.update_data(
        quoted_price_toman=final,
        original_price_toman=original,
        discount_code=row.code,
        discount_amount_toman=discount,
    )
    summary = data.get("checkout_summary") or ""
    await start_checkout(event, db, state, lang, summary_text=summary)


@router.message(forms.ShopBuy.waiting_receipt, F.photo)
async def receive_receipt(event: types.Message, db: AsyncSession, state: FSMContext):
    data = await state.get_data()
    lang = data.get("lang") or await _lang(db, event.from_user.id)
    plan_id = data.get("plan_id")
    admin_id = data.get("admin_id")
    is_custom = bool(data.get("is_custom"))
    plan = await get_shop_plan(db, plan_id) if plan_id else None
    if not admin_id or (not is_custom and not plan):
        await state.clear()
        await event.answer(t(lang, "shop_disabled"))
        return

    file_id = event.photo[-1].file_id
    order_kind = data.get("order_kind") or "purchase"
    renew_user_id = data.get("renew_user_id")
    quoted = data.get("quoted_price_toman")
    if quoted is None and plan is not None:
        quoted = plan.price_toman
    order = await create_shop_order(
        db,
        plan_id=plan.id if plan else None,
        admin_id=admin_id,
        buyer_telegram_id=event.from_user.id,
        buyer_username=event.from_user.username,
        receipt_file_id=file_id,
        order_kind=order_kind,
        renew_user_id=int(renew_user_id) if renew_user_id else None,
        requested_username=data.get("requested_username"),
        custom_data_gb=data.get("custom_data_gb"),
        custom_expire_days=data.get("custom_expire_days"),
        custom_ip_limit=data.get("custom_ip_limit"),
        quoted_price_toman=int(quoted) if quoted is not None else None,
        is_custom=is_custom,
        payment_method=data.get("payment_method") or "card",
        payment_paid=False,
        discount_code=data.get("discount_code"),
        discount_amount_toman=data.get("discount_amount_toman"),
        original_price_toman=data.get("original_price_toman"),
    )
    await state.clear()
    created_key = "renew_order_created" if order_kind == "renewal" else "order_created"
    await event.answer(t(lang, created_key, id=order.id))

    from app.telegram import get_bot

    bot = get_bot()
    if bot:
        buyer = event.from_user.username or str(event.from_user.id)
        plan_name = plan.name if plan else t(lang, "btn_custom_purchase")
        price = format_price(quoted or 0)
        try:
            await notify_all_admins_order(
                db,
                bot=bot,
                buyer_telegram_id=event.from_user.id,
                shop_admin_id=admin_id,
                order_id=order.id,
                buyer_label=buyer,
                plan_name=plan_name,
                price=price,
                file_id=file_id,
                reply_markup_factory=lambda admin_lang: ShopOrderAdminKeyboard(admin_lang, order).as_markup(),
                renewal=order_kind == "renewal",
            )
        except Exception:
            pass


@router.message(forms.ShopBuy.waiting_receipt)
async def receipt_not_photo(event: types.Message, state: FSMContext, db: AsyncSession):
    data = await state.get_data()
    lang = data.get("lang") or await _lang(db, event.from_user.id)
    await event.answer(t(lang, "send_receipt"))
