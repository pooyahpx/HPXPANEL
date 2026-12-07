from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import (
    Admin,
    AdminRole,
    ShopConfig,
    ShopDiscountCode,
    ShopOrder,
    ShopOrderStatus,
    ShopPlan,
    TelegramProfile,
    TelegramSubDelivery,
    TelegramSupportTicket,
    User,
)


async def _assign_sqlite_pk(db: AsyncSession, model, instance) -> None:
    """Shop tables were created with BIGINT PKs; SQLite only autoincrements INTEGER PKs."""
    bind = await db.connection()
    if bind.dialect.name == "sqlite":
        next_id = (await db.execute(select(func.coalesce(func.max(model.id), 0) + 1))).scalar_one()
        instance.id = int(next_id)


async def get_or_create_telegram_profile(db: AsyncSession, telegram_id: int, lang: str | None = None) -> TelegramProfile:
    profile = await db.get(TelegramProfile, telegram_id)
    if profile is None:
        profile = TelegramProfile(telegram_id=telegram_id, lang=lang or "fa")
        db.add(profile)
        await db.commit()
        await db.refresh(profile)
        return profile
    if lang and profile.lang != lang:
        profile.lang = lang
        profile.updated_at = datetime.now(UTC)
        await db.commit()
        await db.refresh(profile)
    return profile


async def get_telegram_lang(db: AsyncSession, telegram_id: int) -> str | None:
    profile = await db.get(TelegramProfile, telegram_id)
    return profile.lang if profile else None


async def set_telegram_lang(db: AsyncSession, telegram_id: int, lang: str) -> TelegramProfile:
    return await get_or_create_telegram_profile(db, telegram_id, lang=lang)


async def set_preferred_shop_admin(
    db: AsyncSession, telegram_id: int, admin_id: int | None
) -> TelegramProfile:
    profile = await get_or_create_telegram_profile(db, telegram_id)
    profile.preferred_shop_admin_id = int(admin_id) if admin_id is not None else None
    profile.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(profile)
    return profile


async def mark_join_notified(db: AsyncSession, telegram_id: int) -> bool:
    profile = await get_or_create_telegram_profile(db, telegram_id)
    if profile.join_notified:
        return False
    profile.join_notified = True
    profile.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(profile)
    return True


async def has_test_claimed(db: AsyncSession, telegram_id: int) -> bool:
    profile = await db.get(TelegramProfile, telegram_id)
    return bool(profile and profile.test_claimed)


async def mark_test_claimed(db: AsyncSession, telegram_id: int) -> None:
    profile = await get_or_create_telegram_profile(db, telegram_id)
    profile.test_claimed = True
    profile.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(profile)


async def reset_test_claimed(db: AsyncSession, telegram_id: int) -> bool:
    """
    Clear the test-claimed flag for one Telegram user so they can claim a test config again.

    Returns True when the profile exists (flag is now cleared), False when the user has no profile.
    The old test account is left untouched.
    """
    profile = await db.get(TelegramProfile, int(telegram_id))
    if profile is None:
        return False
    profile.test_claimed = False
    profile.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(profile)
    return True


async def count_test_claimed(db: AsyncSession) -> int:
    stmt = select(func.count()).select_from(TelegramProfile).where(TelegramProfile.test_claimed.is_(True))
    return int((await db.execute(stmt)).scalar_one() or 0)


async def reset_all_test_claimed(db: AsyncSession, admin_id: int | None = None) -> int:
    """
    Clear ``test_claimed`` for every profile that has it set; returns how many were reset.

    NOTE: ``TelegramProfile.test_claimed`` is a global flag on the profile (not per shop), so the
    reset is bot-wide. ``admin_id`` is accepted for API symmetry/audit only and does not narrow the
    scope. Old test accounts are not deleted.
    """
    del admin_id
    result = await db.execute(select(TelegramProfile).where(TelegramProfile.test_claimed.is_(True)))
    profiles = list(result.scalars().all())
    now = datetime.now(UTC)
    for profile in profiles:
        profile.test_claimed = False
        profile.updated_at = now
    await db.commit()
    return len(profiles)


async def open_support_ticket(db: AsyncSession, buyer_telegram_id: int) -> TelegramSupportTicket:
    ticket = await db.get(TelegramSupportTicket, buyer_telegram_id)
    if ticket is None:
        ticket = TelegramSupportTicket(buyer_telegram_id=buyer_telegram_id, status="open")
        db.add(ticket)
    else:
        ticket.status = "open"
        ticket.handler_admin_id = None
        ticket.handler_username = None
        ticket.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(ticket)
    return ticket


async def get_support_ticket(db: AsyncSession, buyer_telegram_id: int) -> TelegramSupportTicket | None:
    return await db.get(TelegramSupportTicket, buyer_telegram_id)


async def claim_support_ticket(
    db: AsyncSession,
    buyer_telegram_id: int,
    *,
    admin_id: int,
    admin_username: str,
) -> TelegramSupportTicket | None:
    ticket = await db.get(TelegramSupportTicket, buyer_telegram_id)
    if ticket is None or ticket.status != "open":
        return None
    if ticket.handler_admin_id is not None and ticket.handler_admin_id != admin_id:
        return None
    ticket.handler_admin_id = admin_id
    ticket.handler_username = admin_username
    ticket.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(ticket)
    return ticket


async def close_support_ticket(
    db: AsyncSession,
    buyer_telegram_id: int,
    *,
    admin_id: int,
    admin_username: str,
) -> TelegramSupportTicket | None:
    ticket = await db.get(TelegramSupportTicket, buyer_telegram_id)
    if ticket is None:
        return None
    ticket.status = "closed"
    ticket.handler_admin_id = admin_id
    ticket.handler_username = admin_username
    ticket.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(ticket)
    return ticket


async def support_reply_allowed(db: AsyncSession, buyer_telegram_id: int, admin_id: int) -> tuple[bool, str | None]:
    ticket = await get_support_ticket(db, buyer_telegram_id)
    if ticket is None or ticket.status != "open":
        return False, None
    if ticket.handler_admin_id is not None and ticket.handler_admin_id != admin_id:
        return False, ticket.handler_username
    return True, ticket.handler_username


async def get_owner_admin(db: AsyncSession) -> Admin | None:
    stmt = (
        select(Admin)
        .options(selectinload(Admin.role))
        .join(Admin.role)
        .where(AdminRole.is_owner.is_(True))
        .limit(1)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def get_enabled_shop_config(db: AsyncSession) -> ShopConfig | None:
    stmt = select(ShopConfig).where(ShopConfig.enabled.is_(True)).order_by(ShopConfig.id.asc()).limit(1)
    return (await db.execute(stmt)).scalar_one_or_none()


async def list_enabled_shop_configs(db: AsyncSession) -> list[tuple[ShopConfig, Admin]]:
    """Enabled shops with their admin (for multi-shop buyer picker)."""
    stmt = (
        select(ShopConfig, Admin)
        .join(Admin, Admin.id == ShopConfig.admin_id)
        .where(ShopConfig.enabled.is_(True))
        .order_by(ShopConfig.id.asc())
    )
    return list((await db.execute(stmt)).all())


async def get_enabled_shop_config_by_admin_username(db: AsyncSession, username: str) -> ShopConfig | None:
    uname = (username or "").strip().lstrip("@")
    if not uname:
        return None
    stmt = (
        select(ShopConfig)
        .join(Admin, Admin.id == ShopConfig.admin_id)
        .where(ShopConfig.enabled.is_(True), Admin.username == uname)
        .limit(1)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def get_shop_config_by_admin(db: AsyncSession, admin_id: int) -> ShopConfig | None:
    stmt = select(ShopConfig).where(ShopConfig.admin_id == admin_id).limit(1)
    return (await db.execute(stmt)).scalar_one_or_none()


async def upsert_shop_config(
    db: AsyncSession,
    admin_id: int,
    *,
    enabled: bool | None = None,
    card_number: str | None = None,
    card_holder: str | None = None,
    card_note: str | None = None,
    card_photos: list[str] | None = None,
    welcome_note: str | None = None,
    cards: list[dict[str, str]] | None = None,
    test_enabled: bool | None = None,
    test_data_limit: int | None = None,
    test_expire_days: int | None = None,
    test_group_ids: list[int] | None = None,
    custom_enabled: bool | None = None,
    custom_price_per_gb: int | None = None,
    custom_price_per_day: int | None = None,
    custom_price_per_ip: int | None = None,
    custom_min_gb: int | None = None,
    custom_max_gb: int | None = None,
    custom_min_days: int | None = None,
    custom_max_days: int | None = None,
    custom_base_ip: int | None = None,
    custom_group_ids: list[int] | None = None,
    pay_card_enabled: bool | None = None,
    pay_zarinpal_enabled: bool | None = None,
    pay_zarinpal_merchant_id: str | None = None,
    pay_zarinpal_sandbox: bool | None = None,
    pay_idpay_enabled: bool | None = None,
    pay_idpay_api_key: str | None = None,
    pay_idpay_sandbox: bool | None = None,
    pay_nowpayments_enabled: bool | None = None,
    pay_nowpayments_api_key: str | None = None,
    pay_nowpayments_ipn_secret: str | None = None,
    pay_paypal_enabled: bool | None = None,
    pay_paypal_client_id: str | None = None,
    pay_paypal_client_secret: str | None = None,
    pay_paypal_sandbox: bool | None = None,
    pay_stripe_enabled: bool | None = None,
    pay_stripe_secret_key: str | None = None,
    pay_stripe_webhook_secret: str | None = None,
    pay_callback_base_url: str | None = None,
    pay_fx_toman_per_usd: int | None = None,
    pay_unpaid_expire_minutes: int | None = None,
    wallet_enabled: bool | None = None,
    referral_enabled: bool | None = None,
    referral_reward_toman: int | None = None,
    referral_reward_data_gb: float | None = None,
    tutorial_enabled: bool | None = None,
    tutorial_text: str | None = None,
    tutorial_url: str | None = None,
    force_join_enabled: bool | None = None,
    force_join_channel_id: str | None = None,
    force_join_channel_url: str | None = None,
    server_status_enabled: bool | None = None,
    server_status_group_id: int | None = None,
) -> ShopConfig:
    config = await get_shop_config_by_admin(db, admin_id)
    if config is None:
        config = ShopConfig(admin_id=admin_id)
        await _assign_sqlite_pk(db, ShopConfig, config)
        db.add(config)
    if enabled is not None:
        config.enabled = enabled
    if card_number is not None:
        config.card_number = card_number
    if card_holder is not None:
        config.card_holder = card_holder
    if card_note is not None:
        config.card_note = card_note or None
    if card_photos is not None:
        config.card_photos = card_photos
    if welcome_note is not None:
        config.welcome_note = welcome_note
    if cards is not None:
        config.cards = cards
        if cards:
            config.card_number = cards[0].get("number")
            config.card_holder = cards[0].get("holder") or None
        else:
            config.card_number = None
            config.card_holder = None
    if test_enabled is not None:
        config.test_enabled = test_enabled
    if test_data_limit is not None:
        config.test_data_limit = test_data_limit
    if test_expire_days is not None:
        config.test_expire_days = test_expire_days
    if test_group_ids is not None:
        config.test_group_ids = test_group_ids
    if custom_enabled is not None:
        config.custom_enabled = custom_enabled
    if custom_price_per_gb is not None:
        config.custom_price_per_gb = custom_price_per_gb
    if custom_price_per_day is not None:
        config.custom_price_per_day = custom_price_per_day
    if custom_price_per_ip is not None:
        config.custom_price_per_ip = custom_price_per_ip
    if custom_min_gb is not None:
        config.custom_min_gb = custom_min_gb
    if custom_max_gb is not None:
        config.custom_max_gb = custom_max_gb
    if custom_min_days is not None:
        config.custom_min_days = custom_min_days
    if custom_max_days is not None:
        config.custom_max_days = custom_max_days
    if custom_base_ip is not None:
        config.custom_base_ip = custom_base_ip
    if custom_group_ids is not None:
        config.custom_group_ids = custom_group_ids
    if pay_card_enabled is not None:
        config.pay_card_enabled = pay_card_enabled
    if pay_zarinpal_enabled is not None:
        config.pay_zarinpal_enabled = pay_zarinpal_enabled
    if pay_zarinpal_merchant_id is not None and "••••" not in pay_zarinpal_merchant_id:
        config.pay_zarinpal_merchant_id = pay_zarinpal_merchant_id or None
    if pay_zarinpal_sandbox is not None:
        config.pay_zarinpal_sandbox = pay_zarinpal_sandbox
    if pay_idpay_enabled is not None:
        config.pay_idpay_enabled = pay_idpay_enabled
    if pay_idpay_api_key is not None and "••••" not in pay_idpay_api_key:
        config.pay_idpay_api_key = pay_idpay_api_key or None
    if pay_idpay_sandbox is not None:
        config.pay_idpay_sandbox = pay_idpay_sandbox
    if pay_nowpayments_enabled is not None:
        config.pay_nowpayments_enabled = pay_nowpayments_enabled
    if pay_nowpayments_api_key is not None and "••••" not in pay_nowpayments_api_key:
        config.pay_nowpayments_api_key = pay_nowpayments_api_key or None
    if pay_nowpayments_ipn_secret is not None and "••••" not in pay_nowpayments_ipn_secret:
        config.pay_nowpayments_ipn_secret = pay_nowpayments_ipn_secret or None
    if pay_paypal_enabled is not None:
        config.pay_paypal_enabled = pay_paypal_enabled
    if pay_paypal_client_id is not None and "••••" not in pay_paypal_client_id:
        config.pay_paypal_client_id = pay_paypal_client_id or None
    if pay_paypal_client_secret is not None and "••••" not in pay_paypal_client_secret:
        config.pay_paypal_client_secret = pay_paypal_client_secret or None
    if pay_paypal_sandbox is not None:
        config.pay_paypal_sandbox = pay_paypal_sandbox
    if pay_stripe_enabled is not None:
        config.pay_stripe_enabled = pay_stripe_enabled
    if pay_stripe_secret_key is not None and "••••" not in pay_stripe_secret_key:
        config.pay_stripe_secret_key = pay_stripe_secret_key or None
    if pay_stripe_webhook_secret is not None and "••••" not in pay_stripe_webhook_secret:
        config.pay_stripe_webhook_secret = pay_stripe_webhook_secret or None
    if pay_callback_base_url is not None:
        config.pay_callback_base_url = (pay_callback_base_url or "").strip().rstrip("/") or None
    if pay_fx_toman_per_usd is not None:
        config.pay_fx_toman_per_usd = max(1000, int(pay_fx_toman_per_usd))
    if pay_unpaid_expire_minutes is not None:
        config.pay_unpaid_expire_minutes = max(5, min(10080, int(pay_unpaid_expire_minutes)))
    if wallet_enabled is not None:
        config.wallet_enabled = wallet_enabled
    if referral_enabled is not None:
        config.referral_enabled = referral_enabled
    if referral_reward_toman is not None:
        config.referral_reward_toman = max(0, int(referral_reward_toman))
    if referral_reward_data_gb is not None:
        config.referral_reward_data_gb = max(0.0, float(referral_reward_data_gb))
    if tutorial_enabled is not None:
        config.tutorial_enabled = tutorial_enabled
    if tutorial_text is not None:
        config.tutorial_text = tutorial_text or None
    if tutorial_url is not None:
        config.tutorial_url = tutorial_url or None
    if force_join_enabled is not None:
        config.force_join_enabled = force_join_enabled
    if force_join_channel_id is not None:
        config.force_join_channel_id = force_join_channel_id.strip() or None
    if force_join_channel_url is not None:
        config.force_join_channel_url = force_join_channel_url.strip() or None
    if server_status_enabled is not None:
        config.server_status_enabled = server_status_enabled
    if server_status_group_id is not None:
        config.server_status_group_id = int(server_status_group_id) if int(server_status_group_id) > 0 else None
    await db.commit()
    await db.refresh(config)
    return config


async def list_active_plans(db: AsyncSession, admin_id: int) -> list[ShopPlan]:
    stmt = (
        select(ShopPlan)
        .where(ShopPlan.admin_id == admin_id, ShopPlan.is_active.is_(True))
        .order_by(ShopPlan.price_toman.asc(), ShopPlan.id.asc())
    )
    return list((await db.execute(stmt)).scalars().all())


async def list_plans_for_admin(db: AsyncSession, admin_id: int) -> list[ShopPlan]:
    stmt = select(ShopPlan).where(ShopPlan.admin_id == admin_id).order_by(ShopPlan.id.desc())
    return list((await db.execute(stmt)).scalars().all())


async def get_shop_plan(db: AsyncSession, plan_id: int) -> ShopPlan | None:
    return await db.get(ShopPlan, plan_id)


async def create_shop_plan(
    db: AsyncSession,
    *,
    admin_id: int,
    name: str,
    data_limit: int,
    expire_days: int,
    price_toman: int,
    group_ids: list[int] | None = None,
    ip_limit: int | None = None,
    hwid_limit: int | None = None,
) -> ShopPlan:
    plan = ShopPlan(
        admin_id=admin_id,
        name=name,
        data_limit=data_limit,
        expire_days=expire_days,
        price_toman=price_toman,
        group_ids=group_ids or [],
        ip_limit=ip_limit,
        hwid_limit=hwid_limit,
        is_active=True,
    )
    await _assign_sqlite_pk(db, ShopPlan, plan)
    db.add(plan)
    await db.commit()
    await db.refresh(plan)
    return plan


async def set_plan_active(db: AsyncSession, plan: ShopPlan, active: bool) -> ShopPlan:
    plan.is_active = active
    await db.commit()
    await db.refresh(plan)
    return plan


async def update_shop_plan(db: AsyncSession, plan: ShopPlan, **fields) -> ShopPlan:
    for key, value in fields.items():
        setattr(plan, key, value)
    await db.commit()
    await db.refresh(plan)
    return plan


async def delete_shop_plan(db: AsyncSession, plan: ShopPlan) -> None:
    await db.delete(plan)
    await db.commit()


async def create_shop_order(
    db: AsyncSession,
    *,
    plan_id: int | None,
    admin_id: int,
    buyer_telegram_id: int,
    buyer_username: str | None,
    receipt_file_id: str | None = None,
    order_kind: str = "purchase",
    renew_user_id: int | None = None,
    requested_username: str | None = None,
    custom_data_gb: int | None = None,
    custom_expire_days: int | None = None,
    custom_ip_limit: int | None = None,
    quoted_price_toman: int | None = None,
    is_custom: bool = False,
    payment_method: str | None = None,
    payment_ref: str | None = None,
    payment_url: str | None = None,
    payment_paid: bool = False,
    discount_code: str | None = None,
    discount_amount_toman: int | None = None,
    original_price_toman: int | None = None,
) -> ShopOrder:
    kind = (order_kind or "purchase").strip().lower()
    if kind not in ("purchase", "renewal"):
        kind = "purchase"
    method = (payment_method or "card").strip().lower() or "card"
    if payment_paid:
        initial_status = ShopOrderStatus.pending
    elif method != "card" and not receipt_file_id:
        initial_status = ShopOrderStatus.awaiting_payment
    else:
        initial_status = ShopOrderStatus.pending
    code = (discount_code or "").strip().upper() or None
    order = ShopOrder(
        plan_id=plan_id,
        admin_id=admin_id,
        buyer_telegram_id=buyer_telegram_id,
        buyer_username=buyer_username,
        receipt_file_id=receipt_file_id,
        status=initial_status,
        order_kind=kind,
        renew_user_id=renew_user_id if kind == "renewal" else None,
        requested_username=requested_username,
        custom_data_gb=custom_data_gb,
        custom_expire_days=custom_expire_days,
        custom_ip_limit=custom_ip_limit,
        quoted_price_toman=quoted_price_toman,
        is_custom=bool(is_custom),
        payment_method=method,
        payment_ref=payment_ref,
        payment_url=payment_url,
        payment_paid=bool(payment_paid),
        discount_code=code,
        discount_amount_toman=discount_amount_toman,
        original_price_toman=original_price_toman,
    )
    await _assign_sqlite_pk(db, ShopOrder, order)
    db.add(order)
    if code:
        row = await get_shop_discount_by_code(db, admin_id, code)
        if row is not None:
            row.used_count = int(row.used_count or 0) + 1
    await db.commit()
    await db.refresh(order)
    return order


def _normalize_discount_code(code: str) -> str:
    return (code or "").strip().upper()


async def list_shop_discount_codes(db: AsyncSession, admin_id: int) -> list[ShopDiscountCode]:
    result = await db.execute(
        select(ShopDiscountCode)
        .where(ShopDiscountCode.admin_id == admin_id)
        .order_by(ShopDiscountCode.id.desc())
    )
    return list(result.scalars().all())


async def get_shop_discount_code(db: AsyncSession, code_id: int) -> ShopDiscountCode | None:
    return await db.get(ShopDiscountCode, code_id)


async def get_shop_discount_by_code(db: AsyncSession, admin_id: int, code: str) -> ShopDiscountCode | None:
    normalized = _normalize_discount_code(code)
    if not normalized:
        return None
    result = await db.execute(
        select(ShopDiscountCode).where(
            ShopDiscountCode.admin_id == admin_id,
            ShopDiscountCode.code == normalized,
        )
    )
    return result.scalar_one_or_none()


async def create_shop_discount_code(
    db: AsyncSession,
    *,
    admin_id: int,
    code: str,
    percent_off: int | None = None,
    amount_off_toman: int | None = None,
    max_uses: int | None = None,
    expires_at: datetime | None = None,
) -> ShopDiscountCode:
    normalized = _normalize_discount_code(code)
    if not normalized or len(normalized) > 64:
        raise ValueError("invalid discount code")
    if percent_off is None and amount_off_toman is None:
        raise ValueError("percent_off or amount_off_toman required")
    if percent_off is not None:
        percent_off = int(percent_off)
        if percent_off < 1 or percent_off > 100:
            raise ValueError("percent_off must be 1-100")
        amount_off_toman = None
    elif amount_off_toman is not None:
        amount_off_toman = int(amount_off_toman)
        if amount_off_toman < 1:
            raise ValueError("amount_off_toman must be >= 1")
    row = ShopDiscountCode(
        admin_id=admin_id,
        code=normalized,
        percent_off=percent_off,
        amount_off_toman=amount_off_toman,
        max_uses=int(max_uses) if max_uses is not None else None,
        used_count=0,
        is_active=True,
        expires_at=expires_at,
    )
    await _assign_sqlite_pk(db, ShopDiscountCode, row)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


async def toggle_shop_discount_code(db: AsyncSession, row: ShopDiscountCode) -> ShopDiscountCode:
    row.is_active = not bool(row.is_active)
    await db.commit()
    await db.refresh(row)
    return row


async def delete_shop_discount_code(db: AsyncSession, row: ShopDiscountCode) -> None:
    await db.delete(row)
    await db.commit()


async def redeem_shop_discount_code(
    db: AsyncSession,
    *,
    admin_id: int,
    code: str,
    original_toman: int,
) -> tuple[ShopDiscountCode, int, int]:
    """Validate and quote a discount. Returns (row, final_price, discount_amount)."""
    from app.utils.shop_quote import apply_discount_amount

    row = await get_shop_discount_by_code(db, admin_id, code)
    if row is None or not row.is_active:
        raise ValueError("invalid")
    if row.expires_at is not None:
        exp = row.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=UTC)
        if exp < datetime.now(UTC):
            raise ValueError("expired")
    if row.max_uses is not None and int(row.used_count or 0) >= int(row.max_uses):
        raise ValueError("exhausted")
    quote = apply_discount_amount(
        original_toman=original_toman,
        percent_off=row.percent_off,
        amount_off_toman=row.amount_off_toman,
        code=row.code,
    )
    if quote.discount <= 0:
        raise ValueError("invalid")
    return row, quote.final, quote.discount


async def update_shop_order_payment(
    db: AsyncSession,
    order: ShopOrder,
    *,
    payment_ref: str | None = None,
    payment_url: str | None = None,
    payment_paid: bool | None = None,
    receipt_file_id: str | None = None,
) -> ShopOrder:
    if payment_ref is not None:
        order.payment_ref = payment_ref
    if payment_url is not None:
        order.payment_url = payment_url
    if payment_paid is not None:
        order.payment_paid = payment_paid
    if receipt_file_id is not None:
        order.receipt_file_id = receipt_file_id
    await db.commit()
    await db.refresh(order)
    return order


async def get_shop_order_by_payment_ref(db: AsyncSession, payment_ref: str) -> ShopOrder | None:
    if not payment_ref:
        return None
    stmt = select(ShopOrder).where(ShopOrder.payment_ref == payment_ref).limit(1)
    return (await db.execute(stmt)).scalar_one_or_none()


async def get_shop_order(db: AsyncSession, order_id: int) -> ShopOrder | None:
    return await db.get(ShopOrder, order_id)


async def expire_unpaid_shop_orders(
    db: AsyncSession,
    *,
    admin_id: int | None = None,
    now: datetime | None = None,
) -> int:
    """Mark stale awaiting_payment orders as expired. Returns count expired."""
    from datetime import timedelta as td

    moment = now or datetime.now(UTC)
    configs_stmt = select(ShopConfig)
    if admin_id is not None:
        configs_stmt = configs_stmt.where(ShopConfig.admin_id == admin_id)
    configs = list((await db.execute(configs_stmt)).scalars().all())
    if not configs:
        return 0
    expired_count = 0
    for config in configs:
        minutes = int(getattr(config, "pay_unpaid_expire_minutes", 60) or 60)
        cutoff = moment - td(minutes=max(5, minutes))
        stmt = select(ShopOrder).where(
            ShopOrder.admin_id == config.admin_id,
            ShopOrder.status == ShopOrderStatus.awaiting_payment,
            ShopOrder.payment_paid.is_(False),
            ShopOrder.created_at < cutoff,
        )
        rows = list((await db.execute(stmt)).scalars().all())
        for order in rows:
            order.status = ShopOrderStatus.expired
            expired_count += 1
    if expired_count:
        await db.commit()
    return expired_count


async def list_pending_orders(db: AsyncSession, admin_id: int) -> list[ShopOrder]:
    """Pending orders that need admin review (card receipts / paid leftovers)."""
    await expire_unpaid_shop_orders(db, admin_id=admin_id)
    stmt = (
        select(ShopOrder)
        .where(ShopOrder.admin_id == admin_id, ShopOrder.status == ShopOrderStatus.pending)
        .order_by(ShopOrder.id.asc())
    )
    rows = list((await db.execute(stmt)).scalars().all())
    filtered: list[ShopOrder] = []
    for order in rows:
        method = (getattr(order, "payment_method", None) or "card").lower()
        if method == "card" and order.receipt_file_id or getattr(order, "payment_paid", False):
            filtered.append(order)
    return filtered


async def list_orders_for_admin(
    db: AsyncSession,
    admin_id: int,
    *,
    status: ShopOrderStatus | None = None,
    order_kind: str | None = None,
    payment_method: str | None = None,
    payment_paid: bool | None = None,
    offset: int = 0,
    limit: int = 50,
) -> tuple[list[ShopOrder], int]:
    filters = [ShopOrder.admin_id == admin_id]
    if status is not None:
        filters.append(ShopOrder.status == status)
    if order_kind:
        filters.append(ShopOrder.order_kind == order_kind)
    if payment_method:
        from sqlalchemy import or_

        method = payment_method.strip().lower()
        if method == "card":
            filters.append(
                or_(
                    ShopOrder.payment_method.is_(None),
                    ShopOrder.payment_method == "",
                    ShopOrder.payment_method == "card",
                )
            )
        elif method == "online":
            filters.append(ShopOrder.payment_method.is_not(None))
            filters.append(ShopOrder.payment_method != "")
            filters.append(ShopOrder.payment_method != "card")
        else:
            filters.append(ShopOrder.payment_method == method)
    if payment_paid is not None:
        filters.append(ShopOrder.payment_paid.is_(payment_paid))
    base = select(ShopOrder).where(*filters)
    total = int((await db.execute(select(func.count()).select_from(base.subquery()))).scalar_one() or 0)
    stmt = base.order_by(ShopOrder.id.desc()).offset(offset).limit(limit)
    return list((await db.execute(stmt)).scalars().all()), total


async def list_buyer_orders(db: AsyncSession, buyer_telegram_id: int, limit: int = 10) -> list[ShopOrder]:
    stmt = (
        select(ShopOrder)
        .where(ShopOrder.buyer_telegram_id == buyer_telegram_id)
        .order_by(ShopOrder.id.desc())
        .limit(limit)
    )
    return list((await db.execute(stmt)).scalars().all())


async def list_buyer_renewable_accounts(
    db: AsyncSession,
    *,
    buyer_telegram_id: int,
    admin_id: int,
) -> list[tuple[User, ShopOrder]]:
    """Approved purchase/renewal orders for this buyer that still map to an existing panel user."""
    stmt = (
        select(ShopOrder)
        .where(
            ShopOrder.buyer_telegram_id == buyer_telegram_id,
            ShopOrder.admin_id == admin_id,
            ShopOrder.status == ShopOrderStatus.approved,
            ShopOrder.created_user_id.isnot(None),
        )
        .order_by(ShopOrder.id.desc())
    )
    orders = list((await db.execute(stmt)).scalars().all())
    seen: set[int] = set()
    result: list[tuple[User, ShopOrder]] = []
    for order in orders:
        user_id = order.created_user_id
        if user_id is None or user_id in seen:
            continue
        user = await db.get(User, user_id)
        if user is None:
            continue
        seen.add(user_id)
        result.append((user, order))
    return result


async def list_buyer_accounts(db: AsyncSession, buyer_telegram_id: int, *, limit: int = 20) -> list[User]:
    """Panel accounts delivered to this Telegram buyer.

    Covers paid orders (purchase/renewal) and free test configs by combining the
    approved orders with the subscription-delivery table, so accounts bought
    before delivery tracking was added still show up.
    """
    user_ids: list[int] = []

    order_stmt = (
        select(ShopOrder.created_user_id)
        .where(
            ShopOrder.buyer_telegram_id == buyer_telegram_id,
            ShopOrder.status == ShopOrderStatus.approved,
            ShopOrder.created_user_id.isnot(None),
        )
        .order_by(ShopOrder.id.desc())
    )
    for user_id in (await db.execute(order_stmt)).scalars().all():
        if user_id is not None and int(user_id) not in user_ids:
            user_ids.append(int(user_id))

    delivery_stmt = (
        select(TelegramSubDelivery.user_id)
        .where(TelegramSubDelivery.buyer_telegram_id == buyer_telegram_id)
        .order_by(TelegramSubDelivery.id.desc())
    )
    for user_id in (await db.execute(delivery_stmt)).scalars().all():
        if user_id is not None and int(user_id) not in user_ids:
            user_ids.append(int(user_id))

    if not user_ids:
        return []

    user_ids = user_ids[: max(1, limit)]
    users = list((await db.execute(select(User).where(User.id.in_(user_ids)))).scalars().all())
    users_by_id = {int(user.id): user for user in users}
    return [users_by_id[user_id] for user_id in user_ids if user_id in users_by_id]


async def update_order_status(
    db: AsyncSession,
    order: ShopOrder,
    status: ShopOrderStatus,
    *,
    created_user_id: int | None = None,
    note: str | None = None,
) -> ShopOrder:
    order.status = status
    if created_user_id is not None:
        order.created_user_id = created_user_id
    if note is not None:
        order.note = note
    await db.commit()
    await db.refresh(order)
    return order


async def list_telegram_buyer_ids(db: AsyncSession) -> list[int]:
    """All Telegram profile IDs that have started the bot (buyers + anyone who /start-ed)."""
    rows = (await db.execute(select(TelegramProfile.telegram_id))).scalars().all()
    return [int(tid) for tid in rows]


async def get_shop_bot_stats(db: AsyncSession, admin_id: int) -> dict[str, int]:
    """Aggregate join / test / order stats for shop admin overview."""
    total_buyers = int((await db.execute(select(func.count()).select_from(TelegramProfile))).scalar_one() or 0)
    joined = int(
        (
            await db.execute(select(func.count()).select_from(TelegramProfile).where(TelegramProfile.join_notified.is_(True)))
        ).scalar_one()
        or 0
    )
    test_claimed = int(
        (
            await db.execute(select(func.count()).select_from(TelegramProfile).where(TelegramProfile.test_claimed.is_(True)))
        ).scalar_one()
        or 0
    )

    test_row = (
        await db.execute(
            select(
                func.count(User.id),
                func.coalesce(func.sum(User.used_traffic), 0),
            ).where(User.note == "shop test config")
        )
    ).one()
    test_accounts = int(test_row[0] or 0)
    test_used_bytes = int(test_row[1] or 0)

    async def _order_count(status: ShopOrderStatus) -> int:
        return int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(ShopOrder)
                    .where(ShopOrder.admin_id == admin_id, ShopOrder.status == status)
                )
            ).scalar_one()
            or 0
        )

    return {
        "total_buyers": total_buyers,
        "joined": joined,
        "test_claimed": test_claimed,
        "test_accounts": test_accounts,
        "test_used_bytes": test_used_bytes,
        "orders_pending": await _order_count(ShopOrderStatus.pending),
        "orders_approved": await _order_count(ShopOrderStatus.approved),
        "orders_rejected": await _order_count(ShopOrderStatus.rejected),
        "orders_renewed": int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(ShopOrder)
                    .where(
                        ShopOrder.admin_id == admin_id,
                        ShopOrder.status == ShopOrderStatus.approved,
                        ShopOrder.order_kind == "renewal",
                    )
                )
            ).scalar_one()
            or 0
        ),
    }


async def get_sub_delivery_by_user_id(db: AsyncSession, user_id: int) -> TelegramSubDelivery | None:
    stmt = select(TelegramSubDelivery).where(TelegramSubDelivery.user_id == user_id).limit(1)
    return (await db.execute(stmt)).scalar_one_or_none()


async def get_sub_delivery(db: AsyncSession, delivery_id: int) -> TelegramSubDelivery | None:
    return await db.get(TelegramSubDelivery, delivery_id)


async def upsert_sub_delivery(
    db: AsyncSession,
    *,
    user_id: int,
    buyer_telegram_id: int,
    source_type: str,
    source_id: int | None,
    panel_username: str,
    sub_version: str,
) -> TelegramSubDelivery:
    delivery = await get_sub_delivery_by_user_id(db, user_id)
    if delivery is None:
        delivery = TelegramSubDelivery(
            user_id=user_id,
            buyer_telegram_id=buyer_telegram_id,
            source_type=source_type,
            source_id=source_id,
            panel_username=panel_username,
            sub_version=sub_version,
        )
        db.add(delivery)
    else:
        delivery.buyer_telegram_id = buyer_telegram_id
        delivery.source_type = source_type
        delivery.source_id = source_id
        delivery.panel_username = panel_username
        delivery.sub_version = sub_version
        delivery.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(delivery)
    return delivery


async def update_sub_delivery_version(db: AsyncSession, delivery: TelegramSubDelivery, sub_version: str) -> TelegramSubDelivery:
    delivery.sub_version = sub_version
    delivery.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(delivery)
    return delivery


async def list_sub_deliveries(db: AsyncSession, *, offset: int = 0, limit: int = 10) -> tuple[list[TelegramSubDelivery], int]:
    total = int((await db.execute(select(func.count()).select_from(TelegramSubDelivery))).scalar_one() or 0)
    stmt = (
        select(TelegramSubDelivery)
        .order_by(TelegramSubDelivery.id.desc())
        .offset(offset)
        .limit(limit)
    )
    rows = list((await db.execute(stmt)).scalars().all())
    return rows, total


async def list_sub_deliveries_for_check(db: AsyncSession) -> list[TelegramSubDelivery]:
    stmt = select(TelegramSubDelivery).order_by(TelegramSubDelivery.id.asc())
    return list((await db.execute(stmt)).scalars().all())


async def list_approved_orders(
    db: AsyncSession, *, offset: int = 0, limit: int = 10
) -> tuple[list[ShopOrder], int]:
    base = select(ShopOrder).where(
        ShopOrder.status == ShopOrderStatus.approved,
        ShopOrder.created_user_id.isnot(None),
    )
    total = int((await db.execute(select(func.count()).select_from(base.subquery()))).scalar_one() or 0)
    stmt = base.order_by(ShopOrder.id.desc()).offset(offset).limit(limit)
    return list((await db.execute(stmt)).scalars().all()), total
