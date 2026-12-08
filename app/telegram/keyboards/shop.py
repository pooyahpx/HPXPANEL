from enum import Enum

from aiogram.enums import ButtonStyle
from aiogram.filters.callback_data import CallbackData
from aiogram.utils.keyboard import InlineKeyboardBuilder, WebAppInfo

from app.db.models import ShopOrder, ShopPlan
from app.telegram.utils.i18n import buyer_plan_label, format_price, t

_PLAN_BUTTON_STYLES = (ButtonStyle.SUCCESS, ButtonStyle.PRIMARY, ButtonStyle.DANGER)
_PLAN_BUTTON_EMOJIS = ("🟢", "🔵", "🟠")


class LangAction(str, Enum):
    fa = "fa"
    en = "en"


class LangKeyboard(InlineKeyboardBuilder):
    class Callback(CallbackData, prefix="lang"):
        code: str

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.button(text="🇮🇷 فارسی", callback_data=self.Callback(code="fa"))
        self.button(text="🇬🇧 English", callback_data=self.Callback(code="en"))
        self.adjust(2)


class ShopAction(str, Enum):
    home = "home"
    plans = "plans"
    tariffs = "tariffs"
    buy = "buy"
    custom = "custom"
    username_random = "unr"
    username_custom = "unc"
    ip_base = "ipb"
    renew = "renew"
    renew_pick = "rnp"
    renew_buy = "rnb"
    pay_method = "pay"
    apply_discount = "disc"
    clear_discount = "cdsc"
    my_orders = "orders"
    usage = "usage"
    my_configs = "cfgs"
    resend_config = "rcfg"
    lang = "lang"
    support = "support"
    test = "test"
    wallet = "wallet"
    referral = "referral"
    tutorial = "tutorial"
    back = "back"
    pick_seller = "psel"
    server_status = "srvst"
    check_join = "chj"


class ShopKeyboardCallback(CallbackData, prefix="shop"):
    action: ShopAction
    plan_id: int = 0
    user_id: int = 0


class ShopHomeKeyboard(InlineKeyboardBuilder):
    class Callback(CallbackData, prefix="shophome"):
        action: ShopAction

    def __init__(
        self,
        lang: str,
        show_test: bool = False,
        show_wallet: bool = False,
        show_referral: bool = False,
        show_tutorial: bool = False,
        show_server_status: bool = False,
        mini_app_url: str | None = None,
        *args,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        cb = ShopKeyboardCallback
        rows: list[int] = []
        if mini_app_url and str(mini_app_url).startswith("https://"):
            self.button(text=t(lang, "btn_mini_app"), web_app=WebAppInfo(url=str(mini_app_url)))
            rows.append(1)
        # Colored buttons (Bot API style: danger=red, success=green, primary=blue)
        self.button(
            text=t(lang, "btn_buy_new"),
            callback_data=cb(action=ShopAction.plans),
            style=ButtonStyle.DANGER,
        )
        self.button(
            text=t(lang, "btn_tariffs"),
            callback_data=cb(action=ShopAction.tariffs),
        )
        self.button(
            text=t(lang, "btn_my_orders"),
            callback_data=cb(action=ShopAction.my_orders),
            style=ButtonStyle.PRIMARY,
        )
        self.button(
            text=t(lang, "btn_renew"),
            callback_data=cb(action=ShopAction.renew),
            style=ButtonStyle.SUCCESS,
        )
        rows.extend([1, 1, 2])
        self.button(
            text=t(lang, "btn_my_usage"),
            callback_data=cb(action=ShopAction.usage),
            style=ButtonStyle.PRIMARY,
        )
        self.button(
            text=t(lang, "btn_my_configs"),
            callback_data=cb(action=ShopAction.my_configs),
            style=ButtonStyle.SUCCESS,
        )
        rows.append(2)
        if show_test:
            self.button(
                text=t(lang, "btn_test"),
                callback_data=cb(action=ShopAction.test),
                style=ButtonStyle.DANGER,
            )
            rows.append(1)
        extras: list[tuple[str, ShopAction]] = []
        if show_tutorial:
            extras.append(("btn_tutorial", ShopAction.tutorial))
        if show_wallet:
            extras.append(("btn_wallet", ShopAction.wallet))
        if show_referral:
            extras.append(("btn_referral", ShopAction.referral))
        if show_server_status:
            extras.append(("btn_server_status", ShopAction.server_status))
        extras.append(("btn_support", ShopAction.support))
        while extras:
            chunk = extras[:2]
            extras = extras[2:]
            for key, action in chunk:
                self.button(text=t(lang, key), callback_data=cb(action=action))
            rows.append(len(chunk))
        self.button(text=t(lang, "btn_lang"), callback_data=cb(action=ShopAction.lang))
        rows.append(1)
        self.adjust(*rows)


class ShopBackKeyboard(InlineKeyboardBuilder):
    """Single back button used on the read-only buyer screens."""

    def __init__(self, lang: str, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.button(
            text=t(lang, "btn_back"),
            callback_data=ShopKeyboardCallback(action=ShopAction.home),
        )
        self.adjust(1)


class ShopActiveConfigsKeyboard(InlineKeyboardBuilder):
    """Buyer picks which active account config to receive again."""

    def __init__(self, lang: str, accounts: list, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cb = ShopKeyboardCallback
        for user in accounts:
            label = f"🔑 {user.username}"
            if len(label) > 48:
                label = label[:45] + "…"
            self.button(text=label, callback_data=cb(action=ShopAction.resend_config, user_id=int(user.id)))
        self.button(text=t(lang, "btn_back"), callback_data=cb(action=ShopAction.home))
        n = len(accounts)
        if n:
            self.adjust(*([1] * n), 1)
        else:
            self.adjust(1)


class ForceJoinKeyboard(InlineKeyboardBuilder):
    """Gate shown to buyers who have not joined the required channel."""

    def __init__(self, lang: str, channel_url: str | None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        rows: list[int] = []
        if channel_url:
            self.button(text=t(lang, "btn_force_join"), url=channel_url)
            rows.append(1)
        self.button(
            text=t(lang, "btn_force_joined"),
            callback_data=ShopKeyboardCallback(action=ShopAction.check_join),
            style=ButtonStyle.SUCCESS,
        )
        rows.append(1)
        self.adjust(*rows)


class ShopSellerKeyboard(InlineKeyboardBuilder):
    """Buyer picks which admin shop to buy from when multiple are enabled."""

    def __init__(self, lang: str, sellers: list[tuple[int, str]], *args, **kwargs):
        super().__init__(*args, **kwargs)
        cb = ShopKeyboardCallback
        for admin_id, username in sellers:
            label = f"@{username}" if username else f"#{admin_id}"
            self.button(
                text=label,
                callback_data=cb(action=ShopAction.pick_seller, plan_id=int(admin_id)),
            )
        self.adjust(1)


class ShopPlansKeyboard(InlineKeyboardBuilder):
    """Plan list with prices — shown after tapping Plans."""

    def __init__(self, lang: str, plans: list[ShopPlan], *args, custom_enabled: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        cb = ShopKeyboardCallback
        for index, plan in enumerate(plans):
            emoji = _PLAN_BUTTON_EMOJIS[index % len(_PLAN_BUTTON_EMOJIS)]
            name = buyer_plan_label(plan.name)
            label = f"{emoji} {format_price(plan.price_toman)}T · {name}"
            self.button(
                text=label,
                callback_data=cb(action=ShopAction.buy, plan_id=plan.id),
                style=_PLAN_BUTTON_STYLES[index % len(_PLAN_BUTTON_STYLES)],
            )
        if custom_enabled:
            self.button(
                text=t(lang, "btn_custom_purchase"),
                callback_data=cb(action=ShopAction.custom),
                style=ButtonStyle.PRIMARY,
            )
        self.button(
            text=t(lang, "btn_back"),
            callback_data=cb(action=ShopAction.home),
            style=ButtonStyle.DANGER,
        )
        n = len(plans) + (1 if custom_enabled else 0)
        if n:
            self.adjust(*([1] * n), 1)
        else:
            self.adjust(1)


class ShopUsernameKeyboard(InlineKeyboardBuilder):
    def __init__(self, lang: str, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cb = ShopKeyboardCallback
        self.button(text=t(lang, "btn_username_random"), callback_data=cb(action=ShopAction.username_random))
        self.button(text=t(lang, "btn_username_custom"), callback_data=cb(action=ShopAction.username_custom))
        self.button(text=t(lang, "btn_back"), callback_data=cb(action=ShopAction.plans))
        self.adjust(1, 1, 1)


class ShopIpKeyboard(InlineKeyboardBuilder):
    def __init__(self, lang: str, base_ip: int, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cb = ShopKeyboardCallback
        self.button(
            text=t(lang, "btn_ip_base", base=base_ip),
            callback_data=cb(action=ShopAction.ip_base),
        )
        self.button(text=t(lang, "btn_back"), callback_data=cb(action=ShopAction.plans))
        self.adjust(1, 1)


class ShopPayMethodKeyboard(InlineKeyboardBuilder):
    """Buyer chooses an enabled payment gateway. plan_id carries gateway index."""

    def __init__(
        self,
        lang: str,
        gateways: list[str],
        *args,
        has_discount: bool = False,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        cb = ShopKeyboardCallback
        labels = {
            "card": "btn_pay_card",
            "wallet": "btn_pay_wallet",
            "zarinpal": "btn_pay_zarinpal",
            "idpay": "btn_pay_idpay",
            "nowpayments": "btn_pay_nowpayments",
            "paypal": "btn_pay_paypal",
            "stripe": "btn_pay_stripe",
        }
        styles = {
            "wallet": ButtonStyle.SUCCESS,
            "card": ButtonStyle.PRIMARY,
        }
        for index, gw in enumerate(gateways):
            self.button(
                text=t(lang, labels.get(gw, "btn_pay_card")),
                callback_data=cb(action=ShopAction.pay_method, plan_id=index),
                style=styles.get(gw),
            )
        if has_discount:
            self.button(
                text=t(lang, "btn_clear_discount"),
                callback_data=cb(action=ShopAction.clear_discount),
            )
        else:
            self.button(
                text=t(lang, "btn_apply_discount"),
                callback_data=cb(action=ShopAction.apply_discount),
            )
        self.button(text=t(lang, "btn_back"), callback_data=cb(action=ShopAction.home))
        n = len(gateways)
        if n:
            self.adjust(*([1] * n), 1, 1)
        else:
            self.adjust(1, 1)


class ShopRenewAccountsKeyboard(InlineKeyboardBuilder):
    """Buyer picks which existing account to renew."""

    def __init__(self, lang: str, accounts: list[tuple], *args, **kwargs):
        super().__init__(*args, **kwargs)
        cb = ShopKeyboardCallback
        for user, _order in accounts:
            status = getattr(getattr(user, "status", None), "value", str(getattr(user, "status", "") or ""))
            label = f"🔄 {user.username}"
            if status:
                label = f"{label} · {status}"
            if len(label) > 48:
                label = label[:45] + "…"
            self.button(text=label, callback_data=cb(action=ShopAction.renew_pick, user_id=int(user.id)))
        self.button(text=t(lang, "btn_back"), callback_data=cb(action=ShopAction.home))
        n = len(accounts)
        if n:
            self.adjust(*([1] * n), 1)
        else:
            self.adjust(1)


class ShopRenewPlansKeyboard(InlineKeyboardBuilder):
    """Plan list for renewing a specific account."""

    def __init__(self, lang: str, plans: list[ShopPlan], user_id: int, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cb = ShopKeyboardCallback
        for index, plan in enumerate(plans):
            emoji = _PLAN_BUTTON_EMOJIS[index % len(_PLAN_BUTTON_EMOJIS)]
            name = buyer_plan_label(plan.name)
            label = f"{emoji} {format_price(plan.price_toman)}T · {name}"
            self.button(
                text=label,
                callback_data=cb(action=ShopAction.renew_buy, plan_id=plan.id, user_id=user_id),
                style=_PLAN_BUTTON_STYLES[index % len(_PLAN_BUTTON_STYLES)],
            )
        self.button(
            text=t(lang, "btn_back"),
            callback_data=cb(action=ShopAction.renew),
            style=ButtonStyle.DANGER,
        )
        n = len(plans)
        if n:
            self.adjust(*([1] * n), 1)
        else:
            self.adjust(1)


class ShopKeyboard:
    """Backward-compatible namespace for shop callback filters."""

    Callback = ShopKeyboardCallback


class ShopAdminAction(str, Enum):
    home = "home"
    toggle = "toggle"
    set_card = "card"
    add_card = "acard"
    delete_card = "dcard"
    edit_card = "ecard"
    clear_cards = "ccard"
    set_card_note = "cnote"
    set_welcome = "welcome"
    set_card_photos = "cphotos"
    clear_card_photos = "cphclr"
    add_plan = "add"
    list_plans = "list"
    pending = "pending"
    approve = "ok"
    reject = "no"
    toggle_plan = "tp"
    delete_plan = "dp"
    edit_plan = "ep"
    plan_set_name = "psn"
    plan_set_gb = "psg"
    plan_set_days = "psd"
    plan_set_price = "psp"
    plan_set_groups = "psgr"
    plan_set_users = "psu"
    plan_set_hwid = "psh"
    support_reply = "sreply"
    toggle_test = "ttest"
    set_test = "stest"
    toggle_custom = "tcustom"
    set_custom = "scustom"
    payments = "pays"
    toggle_pay = "tpay"
    set_pay = "spay"
    toggle_wallet = "twallet"
    credit_wallet = "cwallet"
    toggle_referral = "tref"
    set_referral = "sref"
    toggle_tutorial = "ttut"
    set_tutorial = "stut"
    broadcast = "bcast"
    resend_subs_domain = "rsdom"
    resend_subs_domain_confirm = "rsdomc"
    stats = "stats"
    accounting = "acct"
    discounts = "discs"
    add_discount = "adisc"
    toggle_discount = "tdisc"
    delete_discount = "ddisc"
    force_join = "fj"
    toggle_force_join = "tfj"
    set_force_join_channel = "sfjc"
    set_force_join_url = "sfju"
    server_status = "ss"
    toggle_server_status = "tss"
    set_status_group = "ssg"
    pick_status_group = "pssg"
    reset_test = "rt"
    reset_test_all = "rta"
    reset_test_all_confirm = "rtac"
    reset_test_one = "rto"


class ShopAdminKeyboard(InlineKeyboardBuilder):
    class Callback(CallbackData, prefix="shopadm"):
        action: ShopAdminAction
        id: int = 0

    def __init__(self, lang: str, enabled: bool, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.button(
            text=t(lang, "btn_disable") if enabled else t(lang, "btn_enable"),
            callback_data=self.Callback(action=ShopAdminAction.toggle),
        )
        self.button(text=t(lang, "btn_set_card"), callback_data=self.Callback(action=ShopAdminAction.set_card))
        self.button(text=t(lang, "btn_stats"), callback_data=self.Callback(action=ShopAdminAction.stats))
        self.button(text=t(lang, "btn_accounting"), callback_data=self.Callback(action=ShopAdminAction.accounting))
        self.button(text=t(lang, "btn_welcome"), callback_data=self.Callback(action=ShopAdminAction.set_welcome))
        self.button(text=t(lang, "btn_card_note"), callback_data=self.Callback(action=ShopAdminAction.set_card_note))
        self.button(
            text=t(lang, "btn_card_photos"), callback_data=self.Callback(action=ShopAdminAction.set_card_photos)
        )
        self.button(text=t(lang, "btn_test_settings"), callback_data=self.Callback(action=ShopAdminAction.set_test))
        self.button(text=t(lang, "btn_toggle_test"), callback_data=self.Callback(action=ShopAdminAction.toggle_test))
        self.button(text=t(lang, "btn_custom_settings"), callback_data=self.Callback(action=ShopAdminAction.set_custom))
        self.button(
            text=t(lang, "btn_toggle_custom"), callback_data=self.Callback(action=ShopAdminAction.toggle_custom)
        )
        self.button(text=t(lang, "btn_payments"), callback_data=self.Callback(action=ShopAdminAction.payments))
        self.button(
            text=t(lang, "btn_toggle_wallet"), callback_data=self.Callback(action=ShopAdminAction.toggle_wallet)
        )
        self.button(
            text=t(lang, "btn_credit_wallet"), callback_data=self.Callback(action=ShopAdminAction.credit_wallet)
        )
        self.button(
            text=t(lang, "btn_toggle_referral"), callback_data=self.Callback(action=ShopAdminAction.toggle_referral)
        )
        self.button(text=t(lang, "btn_set_referral"), callback_data=self.Callback(action=ShopAdminAction.set_referral))
        self.button(
            text=t(lang, "btn_toggle_tutorial"), callback_data=self.Callback(action=ShopAdminAction.toggle_tutorial)
        )
        self.button(text=t(lang, "btn_set_tutorial"), callback_data=self.Callback(action=ShopAdminAction.set_tutorial))
        self.button(text=t(lang, "btn_broadcast"), callback_data=self.Callback(action=ShopAdminAction.broadcast))
        self.button(
            text=t(lang, "btn_resend_subs_domain"),
            callback_data=self.Callback(action=ShopAdminAction.resend_subs_domain),
        )
        self.button(text=t(lang, "btn_force_join_menu"), callback_data=self.Callback(action=ShopAdminAction.force_join))
        self.button(
            text=t(lang, "btn_server_status_menu"), callback_data=self.Callback(action=ShopAdminAction.server_status)
        )
        self.button(text=t(lang, "btn_reset_test_menu"), callback_data=self.Callback(action=ShopAdminAction.reset_test))
        self.button(text=t(lang, "btn_add_plan"), callback_data=self.Callback(action=ShopAdminAction.add_plan))
        self.button(text=t(lang, "btn_list_plans"), callback_data=self.Callback(action=ShopAdminAction.list_plans))
        self.button(text=t(lang, "btn_discounts"), callback_data=self.Callback(action=ShopAdminAction.discounts))
        self.button(text=t(lang, "btn_pending"), callback_data=self.Callback(action=ShopAdminAction.pending))
        self.button(text=t(lang, "btn_back"), callback_data=self.Callback(action=ShopAdminAction.home, id=-1))
        self.adjust(2, 2, 2, 2, 2, 2, 2, 2, 2, 1, 1, 2, 1, 2, 2, 1)


class ShopAdminForceJoinKeyboard(InlineKeyboardBuilder):
    def __init__(self, lang: str, enabled: bool, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cb = ShopAdminKeyboard.Callback
        self.button(
            text=t(lang, "btn_fj_disable") if enabled else t(lang, "btn_fj_enable"),
            callback_data=cb(action=ShopAdminAction.toggle_force_join),
        )
        self.button(
            text=t(lang, "btn_fj_set_channel"), callback_data=cb(action=ShopAdminAction.set_force_join_channel)
        )
        self.button(text=t(lang, "btn_fj_set_url"), callback_data=cb(action=ShopAdminAction.set_force_join_url))
        self.button(text=t(lang, "btn_back"), callback_data=cb(action=ShopAdminAction.home))
        self.adjust(1, 1, 1, 1)


class ShopAdminServerStatusKeyboard(InlineKeyboardBuilder):
    def __init__(self, lang: str, enabled: bool, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cb = ShopAdminKeyboard.Callback
        self.button(
            text=t(lang, "btn_ss_disable") if enabled else t(lang, "btn_ss_enable"),
            callback_data=cb(action=ShopAdminAction.toggle_server_status),
        )
        self.button(text=t(lang, "btn_ss_set_group"), callback_data=cb(action=ShopAdminAction.set_status_group, id=0))
        self.button(text=t(lang, "btn_back"), callback_data=cb(action=ShopAdminAction.home))
        self.adjust(1, 1, 1)


STATUS_GROUPS_PAGE_SIZE = 8


class ShopAdminStatusGroupsKeyboard(InlineKeyboardBuilder):
    """Paginated list of panel groups; picking one saves ``server_status_group_id``."""

    def __init__(
        self,
        lang: str,
        groups: list[tuple[int, str]],
        page: int,
        total: int,
        selected_id: int | None = None,
        *args,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        cb = ShopAdminKeyboard.Callback
        for group_id, name in groups:
            mark = "✅ " if selected_id is not None and int(group_id) == int(selected_id) else ""
            label = f"{mark}{name}"
            if len(label) > 40:
                label = label[:37] + "…"
            self.button(text=label, callback_data=cb(action=ShopAdminAction.pick_status_group, id=int(group_id)))
        nav = 0
        if page > 0:
            self.button(text="◀️", callback_data=cb(action=ShopAdminAction.set_status_group, id=page - 1))
            nav += 1
        if (page + 1) * STATUS_GROUPS_PAGE_SIZE < total:
            self.button(text="▶️", callback_data=cb(action=ShopAdminAction.set_status_group, id=page + 1))
            nav += 1
        self.button(text=t(lang, "btn_back"), callback_data=cb(action=ShopAdminAction.server_status))
        rows = [1] * len(groups)
        if nav:
            rows.append(nav)
        rows.append(1)
        self.adjust(*rows)


class ShopAdminResetTestKeyboard(InlineKeyboardBuilder):
    def __init__(self, lang: str, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cb = ShopAdminKeyboard.Callback
        self.button(text=t(lang, "btn_rt_all"), callback_data=cb(action=ShopAdminAction.reset_test_all))
        self.button(text=t(lang, "btn_rt_one"), callback_data=cb(action=ShopAdminAction.reset_test_one))
        self.button(text=t(lang, "btn_back"), callback_data=cb(action=ShopAdminAction.home))
        self.adjust(1, 1, 1)


class ShopAdminResetTestConfirmKeyboard(InlineKeyboardBuilder):
    def __init__(self, lang: str, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cb = ShopAdminKeyboard.Callback
        self.button(
            text=t(lang, "btn_rt_confirm"),
            callback_data=cb(action=ShopAdminAction.reset_test_all_confirm),
            style=ButtonStyle.DANGER,
        )
        self.button(text=t(lang, "btn_back"), callback_data=cb(action=ShopAdminAction.reset_test))
        self.adjust(1, 1)


# id encoding for payment admin callbacks
PAY_GW_CARD = 1
PAY_GW_ZARINPAL = 2
PAY_GW_IDPAY = 3
PAY_GW_NOWPAYMENTS = 4
PAY_GW_PAYPAL = 5
PAY_GW_STRIPE = 6
PAY_GW_CALLBACK = 7
PAY_GW_FX = 8
PAY_GW_EXPIRE = 9

PAY_GW_BY_ID = {
    PAY_GW_CARD: "card",
    PAY_GW_ZARINPAL: "zarinpal",
    PAY_GW_IDPAY: "idpay",
    PAY_GW_NOWPAYMENTS: "nowpayments",
    PAY_GW_PAYPAL: "paypal",
    PAY_GW_STRIPE: "stripe",
}


class ShopAdminPaymentsKeyboard(InlineKeyboardBuilder):
    def __init__(self, lang: str, config, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cb = ShopAdminKeyboard.Callback

        def _on(flag: bool) -> str:
            return "✅" if flag else "⏹"

        self.button(
            text=f"{_on(bool(getattr(config, 'pay_card_enabled', True)))} {t(lang, 'btn_pay_card')}",
            callback_data=cb(action=ShopAdminAction.toggle_pay, id=PAY_GW_CARD),
        )
        self.button(
            text=f"{_on(bool(getattr(config, 'pay_zarinpal_enabled', False)))} {t(lang, 'btn_pay_zarinpal')}",
            callback_data=cb(action=ShopAdminAction.toggle_pay, id=PAY_GW_ZARINPAL),
        )
        self.button(
            text=t(lang, "btn_set_zarinpal"),
            callback_data=cb(action=ShopAdminAction.set_pay, id=PAY_GW_ZARINPAL),
        )
        self.button(
            text=f"{_on(bool(getattr(config, 'pay_idpay_enabled', False)))} {t(lang, 'btn_pay_idpay')}",
            callback_data=cb(action=ShopAdminAction.toggle_pay, id=PAY_GW_IDPAY),
        )
        self.button(
            text=t(lang, "btn_set_idpay"),
            callback_data=cb(action=ShopAdminAction.set_pay, id=PAY_GW_IDPAY),
        )
        self.button(
            text=f"{_on(bool(getattr(config, 'pay_nowpayments_enabled', False)))} {t(lang, 'btn_pay_nowpayments')}",
            callback_data=cb(action=ShopAdminAction.toggle_pay, id=PAY_GW_NOWPAYMENTS),
        )
        self.button(
            text=t(lang, "btn_set_nowpayments"),
            callback_data=cb(action=ShopAdminAction.set_pay, id=PAY_GW_NOWPAYMENTS),
        )
        self.button(
            text=f"{_on(bool(getattr(config, 'pay_paypal_enabled', False)))} {t(lang, 'btn_pay_paypal')}",
            callback_data=cb(action=ShopAdminAction.toggle_pay, id=PAY_GW_PAYPAL),
        )
        self.button(
            text=t(lang, "btn_set_paypal"),
            callback_data=cb(action=ShopAdminAction.set_pay, id=PAY_GW_PAYPAL),
        )
        self.button(
            text=f"{_on(bool(getattr(config, 'pay_stripe_enabled', False)))} {t(lang, 'btn_pay_stripe')}",
            callback_data=cb(action=ShopAdminAction.toggle_pay, id=PAY_GW_STRIPE),
        )
        self.button(
            text=t(lang, "btn_set_stripe"),
            callback_data=cb(action=ShopAdminAction.set_pay, id=PAY_GW_STRIPE),
        )
        self.button(
            text=t(lang, "btn_set_callback_url"),
            callback_data=cb(action=ShopAdminAction.set_pay, id=PAY_GW_CALLBACK),
        )
        fx_rate = int(getattr(config, "pay_fx_toman_per_usd", None) or 600_000)
        expire_m = int(getattr(config, "pay_unpaid_expire_minutes", None) or 60)
        self.button(
            text=t(lang, "btn_set_fx", rate=f"{fx_rate:,}"),
            callback_data=cb(action=ShopAdminAction.set_pay, id=PAY_GW_FX),
        )
        self.button(
            text=t(lang, "btn_set_expire", minutes=expire_m),
            callback_data=cb(action=ShopAdminAction.set_pay, id=PAY_GW_EXPIRE),
        )
        self.button(text=t(lang, "btn_back"), callback_data=cb(action=ShopAdminAction.home))
        self.adjust(1, 2, 2, 2, 2, 2, 1, 1, 1, 1)


class ShopAdminCardsKeyboard(InlineKeyboardBuilder):
    def __init__(self, lang: str, cards: list[dict[str, str]], *args, **kwargs):
        super().__init__(*args, **kwargs)
        cb = ShopAdminKeyboard.Callback
        for index, card in enumerate(cards):
            number = card.get("number", "")
            label = f"{index + 1}. {number}"
            if len(label) > 28:
                label = label[:25] + "…"
            self.button(text=label, callback_data=cb(action=ShopAdminAction.edit_card, id=index))
            self.button(text=t(lang, "btn_delete"), callback_data=cb(action=ShopAdminAction.delete_card, id=index))
        if len(cards) < 3:
            self.button(text=t(lang, "btn_add_card"), callback_data=cb(action=ShopAdminAction.add_card))
        if cards:
            self.button(text=t(lang, "btn_clear_cards"), callback_data=cb(action=ShopAdminAction.clear_cards))
        self.button(text=t(lang, "btn_back"), callback_data=cb(action=ShopAdminAction.home))
        rows: list[int] = []
        for _ in cards:
            rows.append(2)
        if len(cards) < 3:
            rows.append(1)
        if cards:
            rows.append(1)
        rows.append(1)
        self.adjust(*rows)


class ShopAdminPlansKeyboard(InlineKeyboardBuilder):
    def __init__(self, lang: str, plans: list[ShopPlan], *args, **kwargs):
        super().__init__(*args, **kwargs)
        cb = ShopAdminKeyboard.Callback
        for plan in plans:
            state = t(lang, "active") if plan.is_active else t(lang, "inactive")
            self.button(
                text=f"✏️ {plan.name} ({state})",
                callback_data=cb(action=ShopAdminAction.edit_plan, id=plan.id),
            )
            self.button(
                text=t(lang, "btn_toggle_plan"),
                callback_data=cb(action=ShopAdminAction.toggle_plan, id=plan.id),
            )
            self.button(
                text=t(lang, "btn_delete"),
                callback_data=cb(action=ShopAdminAction.delete_plan, id=plan.id),
            )
        self.button(text=t(lang, "btn_back"), callback_data=cb(action=ShopAdminAction.home))
        if not plans:
            self.adjust(1)
            return
        rows: list[int] = []
        for _ in plans:
            rows.extend([1, 2])
        rows.append(1)
        self.adjust(*rows)


class ShopAdminPlanEditKeyboard(InlineKeyboardBuilder):
    PLAN_FIELD_ACTIONS = (
        ShopAdminAction.plan_set_name,
        ShopAdminAction.plan_set_gb,
        ShopAdminAction.plan_set_days,
        ShopAdminAction.plan_set_price,
        ShopAdminAction.plan_set_groups,
        ShopAdminAction.plan_set_users,
        ShopAdminAction.plan_set_hwid,
    )

    def __init__(self, lang: str, plan_id: int, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cb = ShopAdminKeyboard.Callback
        labels = (
            "btn_edit_plan_name",
            "btn_edit_plan_gb",
            "btn_edit_plan_days",
            "btn_edit_plan_price",
            "btn_edit_plan_groups",
            "btn_edit_plan_users",
            "btn_edit_plan_hwid",
        )
        for action, label_key in zip(self.PLAN_FIELD_ACTIONS, labels, strict=True):
            self.button(text=t(lang, label_key), callback_data=cb(action=action, id=plan_id))
        self.button(text=t(lang, "btn_back"), callback_data=cb(action=ShopAdminAction.list_plans))
        self.adjust(2, 2, 2, 1, 1)


class ShopOrderAdminKeyboard(InlineKeyboardBuilder):
    def __init__(self, lang: str, order: ShopOrder, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.button(
            text=t(lang, "btn_approve"),
            callback_data=ShopAdminKeyboard.Callback(action=ShopAdminAction.approve, id=order.id),
        )
        self.button(
            text=t(lang, "btn_reject"),
            callback_data=ShopAdminKeyboard.Callback(action=ShopAdminAction.reject, id=order.id),
        )
        self.adjust(2)


class SupportReplyKeyboard(InlineKeyboardBuilder):
    def __init__(self, lang: str, buyer_telegram_id: int, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.button(
            text=t(lang, "btn_support_reply"),
            callback_data=ShopAdminKeyboard.Callback(action=ShopAdminAction.support_reply, id=buyer_telegram_id),
        )


class ShopAdminDiscountsKeyboard(InlineKeyboardBuilder):
    def __init__(self, lang: str, codes: list, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cb = ShopAdminKeyboard.Callback
        for row in codes:
            status = "✅" if row.is_active else "⏸"
            if row.percent_off:
                deal = f"{row.percent_off}%"
            else:
                deal = format_price(int(row.amount_off_toman or 0))
            uses = f"{int(row.used_count or 0)}"
            if row.max_uses is not None:
                uses += f"/{int(row.max_uses)}"
            label = f"{status} {row.code} · {deal} · {uses}"
            self.button(text=label, callback_data=cb(action=ShopAdminAction.toggle_discount, id=row.id))
            self.button(text=t(lang, "btn_delete"), callback_data=cb(action=ShopAdminAction.delete_discount, id=row.id))
        self.button(text=t(lang, "btn_add_discount"), callback_data=cb(action=ShopAdminAction.add_discount))
        self.button(text=t(lang, "btn_back"), callback_data=cb(action=ShopAdminAction.home))
        n = len(codes)
        if n:
            self.adjust(*([2] * n), 1, 1)
        else:
            self.adjust(1, 1)
