"""Юнит-тесты чистой логики новогоднего ивента (без БД)."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import ny_event_service as ny


def _settings(
    *,
    is_active: bool = True,
    starts_at: datetime | None = None,
    ends_at: datetime | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(is_active=is_active, starts_at=starts_at, ends_at=ends_at)


def test_event_window_respects_active_and_dates() -> None:
    now = datetime(2026, 12, 11, 12, 0, 0)
    assert ny.is_event_window_open(_settings(is_active=False), now=now) is False
    assert ny.is_event_window_open(
        _settings(is_active=True, starts_at=now + timedelta(hours=1)),
        now=now,
    ) is False
    assert ny.is_event_window_open(
        _settings(is_active=True, ends_at=now - timedelta(seconds=1)),
        now=now,
    ) is False
    assert ny.is_event_window_open(
        _settings(
            is_active=True,
            starts_at=now - timedelta(days=1),
            ends_at=now + timedelta(days=1),
        ),
        now=now,
    ) is True


def test_banner_visible_only_during_window_or_14_day_grace() -> None:
    ends = datetime(2026, 12, 10, 0, 0, 0)
    settings = _settings(
        is_active=True,
        starts_at=ends - timedelta(days=10),
        ends_at=ends,
    )
    assert ny.is_banner_visible(settings, now=ends - timedelta(hours=1)) is True
    assert ny.is_banner_visible(settings, now=ends + timedelta(days=1)) is True
    assert ny.is_banner_visible(settings, now=ends + timedelta(days=14)) is True
    assert ny.is_banner_visible(settings, now=ends + timedelta(days=14, seconds=1)) is False


def test_banner_hidden_when_no_ends_at_and_inactive() -> None:
    now = datetime(2026, 12, 11, 12, 0, 0)
    settings = _settings(is_active=False, ends_at=None)
    assert ny.is_banner_visible(settings, now=now) is False


def test_resolve_user_state_matrix() -> None:
    assert ny.resolve_user_state(None) == "eligible"
    assert (
        ny.resolve_user_state(
            SimpleNamespace(gift_opened_at=None, certificate_id=10),
        )
        == "gift_reserved"
    )
    assert (
        ny.resolve_user_state(
            SimpleNamespace(gift_opened_at=datetime(2026, 12, 1), certificate_id=10),
        )
        == "gift_opened"
    )


def test_no_stock_message_has_no_photo_wall() -> None:
    message = str(ny._NO_STOCK_DETAIL["message"]).lower()
    assert "фото" not in message
    assert "стен" not in message
    assert ny._NO_STOCK_DETAIL["code"] == "NO_STOCK"


def test_banner_grace_ends_at_offset() -> None:
    ends = datetime(2026, 12, 10, 15, 30, 0)
    settings = _settings(ends_at=ends)
    assert ny.banner_grace_ends_at(settings) == ends + timedelta(days=14)
    assert ny.banner_grace_ends_at(_settings(ends_at=None)) is None


if __name__ == "__main__":
    test_event_window_respects_active_and_dates()
    test_banner_visible_only_during_window_or_14_day_grace()
    test_banner_hidden_when_no_ends_at_and_inactive()
    test_resolve_user_state_matrix()
    test_no_stock_message_has_no_photo_wall()
    test_banner_grace_ends_at_offset()
    print("ok")
