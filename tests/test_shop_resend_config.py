from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.db.models import UserStatus
from app.telegram.handlers.shop import (
    _is_active_buyer_account,
    buyer_my_configs,
    buyer_resend_config,
)
from app.telegram.keyboards.shop import (
    ShopAction,
    ShopActiveConfigsKeyboard,
    ShopHomeKeyboard,
    ShopKeyboardCallback,
)
from app.telegram.utils.i18n import t


def test_shop_home_keyboard_has_resend_config_button():
    for lang in ("fa", "en"):
        markup = ShopHomeKeyboard(lang).as_markup()
        callbacks = [btn.callback_data for row in markup.inline_keyboard for btn in row if btn.callback_data]
        expected_cb = ShopKeyboardCallback(action=ShopAction.my_configs).pack()
        assert expected_cb in callbacks


def test_shop_active_configs_keyboard_lists_accounts():
    accounts = [
        SimpleNamespace(id=10, username="alice", status=UserStatus.active),
        SimpleNamespace(id=20, username="bob", status=UserStatus.on_hold),
    ]
    markup = ShopActiveConfigsKeyboard("fa", accounts).as_markup()
    callbacks = [btn.callback_data for row in markup.inline_keyboard for btn in row]
    assert ShopKeyboardCallback(action=ShopAction.resend_config, user_id=10).pack() in callbacks
    assert ShopKeyboardCallback(action=ShopAction.resend_config, user_id=20).pack() in callbacks
    assert ShopKeyboardCallback(action=ShopAction.home).pack() in callbacks


def test_is_active_buyer_account():
    assert _is_active_buyer_account(SimpleNamespace(status=UserStatus.active)) is True
    assert _is_active_buyer_account(SimpleNamespace(status=UserStatus.on_hold)) is True
    assert _is_active_buyer_account(SimpleNamespace(status=UserStatus.disabled)) is False
    assert _is_active_buyer_account(SimpleNamespace(status=UserStatus.limited)) is False
    assert _is_active_buyer_account(SimpleNamespace(status=UserStatus.expired)) is False


def _make_callback_event(telegram_id: int = 12345):
    message = SimpleNamespace(
        edit_text=AsyncMock(),
        answer=AsyncMock(),
        answer_photo=AsyncMock(),
        answer_document=AsyncMock(),
    )
    return SimpleNamespace(
        from_user=SimpleNamespace(id=telegram_id),
        message=message,
        answer=AsyncMock(),
    )


@pytest.mark.asyncio
async def test_buyer_my_configs_empty():
    event = _make_callback_event()
    config = SimpleNamespace(enabled=True)
    inactive = [SimpleNamespace(id=1, username="old", status=UserStatus.expired)]

    with (
        patch("app.telegram.handlers.shop._lang", new=AsyncMock(return_value="fa")),
        patch("app.telegram.handlers.shop.get_buyer_shop_config", new=AsyncMock(return_value=config)),
        patch("app.telegram.handlers.shop.list_buyer_accounts", new=AsyncMock(return_value=inactive)),
    ):
        await buyer_my_configs(event, db=None, state=None)

    event.message.edit_text.assert_awaited_once()
    assert event.message.edit_text.call_args.args[0] == t("fa", "my_configs_empty")
    event.answer.assert_awaited_once()


@pytest.mark.asyncio
async def test_buyer_my_configs_single_active_delivers_directly():
    event = _make_callback_event()
    config = SimpleNamespace(enabled=True)
    active = SimpleNamespace(id=7, username="alice", status=UserStatus.active)

    with (
        patch("app.telegram.handlers.shop._lang", new=AsyncMock(return_value="fa")),
        patch("app.telegram.handlers.shop.get_buyer_shop_config", new=AsyncMock(return_value=config)),
        patch("app.telegram.handlers.shop.list_buyer_accounts", new=AsyncMock(return_value=[active])),
        patch("app.telegram.handlers.shop._deliver_buyer_config", new=AsyncMock()) as mock_deliver,
    ):
        await buyer_my_configs(event, db=None, state=None)

    mock_deliver.assert_awaited_once_with(None, event.message, "fa", active)
    event.answer.assert_awaited_once_with(t("fa", "my_configs_sent_alert"))


@pytest.mark.asyncio
async def test_buyer_my_configs_multiple_active_shows_picker():
    event = _make_callback_event()
    config = SimpleNamespace(enabled=True)
    accounts = [
        SimpleNamespace(id=7, username="alice", status=UserStatus.active),
        SimpleNamespace(id=8, username="bob", status=UserStatus.on_hold),
        SimpleNamespace(id=9, username="expired_one", status=UserStatus.expired),
    ]

    with (
        patch("app.telegram.handlers.shop._lang", new=AsyncMock(return_value="en")),
        patch("app.telegram.handlers.shop.get_buyer_shop_config", new=AsyncMock(return_value=config)),
        patch("app.telegram.handlers.shop.list_buyer_accounts", new=AsyncMock(return_value=accounts)),
    ):
        await buyer_my_configs(event, db=None, state=None)

    event.message.edit_text.assert_awaited_once()
    markup = event.message.edit_text.call_args.kwargs["reply_markup"]
    callbacks = [btn.callback_data for row in markup.inline_keyboard for btn in row]
    assert ShopKeyboardCallback(action=ShopAction.resend_config, user_id=7).pack() in callbacks
    assert ShopKeyboardCallback(action=ShopAction.resend_config, user_id=8).pack() in callbacks
    assert ShopKeyboardCallback(action=ShopAction.resend_config, user_id=9).pack() not in callbacks


@pytest.mark.asyncio
async def test_buyer_resend_config_validates_active_ownership():
    event = _make_callback_event()
    config = SimpleNamespace(enabled=True)
    active = SimpleNamespace(id=7, username="alice", status=UserStatus.active)
    expired = SimpleNamespace(id=9, username="expired_one", status=UserStatus.expired)

    with (
        patch("app.telegram.handlers.shop._lang", new=AsyncMock(return_value="fa")),
        patch("app.telegram.handlers.shop.get_buyer_shop_config", new=AsyncMock(return_value=config)),
        patch("app.telegram.handlers.shop.list_buyer_accounts", new=AsyncMock(return_value=[active, expired])),
        patch("app.telegram.handlers.shop._deliver_buyer_config", new=AsyncMock()) as mock_deliver,
    ):
        await buyer_resend_config(
            event,
            ShopKeyboardCallback(action=ShopAction.resend_config, user_id=9),
            db=None,
            state=None,
        )
        mock_deliver.assert_not_awaited()
        event.answer.assert_awaited_once_with(t("fa", "my_configs_not_active"), show_alert=True)

        event.answer.reset_mock()
        await buyer_resend_config(
            event,
            ShopKeyboardCallback(action=ShopAction.resend_config, user_id=7),
            db=None,
            state=None,
        )
        mock_deliver.assert_awaited_once_with(None, event.message, "fa", active)
        event.answer.assert_awaited_once_with(t("fa", "my_configs_sent_alert"))
