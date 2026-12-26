"""Юнит-тесты чистой логики новогоднего ивента (без БД)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import ny_event_service as ny


def _settings(
    *,
    is_active: bool = True,
    starts_at: datetime | None = None,
    ends_at: datetime | None = None,
    taps_required: int = 7,
    photo_moderation_required: bool = False,
    low_stock_threshold: int = 20,
    force_ended: bool = False,
    updated_at: datetime | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        is_active=is_active,
        starts_at=starts_at,
        ends_at=ends_at,
        taps_required=taps_required,
        photo_moderation_required=photo_moderation_required,
        low_stock_threshold=low_stock_threshold,
        force_ended=force_ended,
        updated_at=updated_at or datetime(2026, 12, 1, 0, 0, 0),
    )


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


def test_force_ended_hides_banner_grace_and_profile_entry() -> None:
    ends = datetime(2026, 12, 10, 0, 0, 0)
    settings = _settings(
        is_active=False,
        starts_at=ends - timedelta(days=10),
        ends_at=ends,
        force_ended=True,
    )
    assert ny.is_event_window_open(settings, now=ends - timedelta(hours=1)) is False
    assert ny.is_banner_visible(settings, now=ends + timedelta(days=1)) is False
    assert ny.banner_grace_ends_at(settings) is None
    assert ny.is_profile_entry_visible(settings) is False
    soft = _settings(is_active=False, ends_at=ends, force_ended=False)
    assert ny.is_profile_entry_visible(soft) is True
    assert ny.is_banner_visible(soft, now=ends + timedelta(days=1)) is True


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


def test_utc_iso_appends_z() -> None:
    assert ny._utc_iso(None) is None
    assert ny._utc_iso(datetime(2026, 12, 11, 9, 0, 0)) == "2026-12-11T09:00:00Z"
    aware = datetime(2026, 12, 11, 12, 0, 0, tzinfo=timezone(timedelta(hours=3)))
    assert ny._utc_iso(aware) == "2026-12-11T09:00:00Z"


def test_serialize_settings_includes_banner_until_and_z() -> None:
    ends = datetime(2026, 12, 10, 0, 0, 0)
    settings = _settings(
        is_active=True,
        starts_at=ends - timedelta(days=5),
        ends_at=ends,
        updated_at=datetime(2026, 12, 9, 12, 0, 0),
    )
    payload = ny.serialize_settings(settings)
    assert payload["starts_at"].endswith("Z")
    assert payload["ends_at"].endswith("Z")
    assert payload["banner_until"] == "2026-12-24T00:00:00Z"
    assert payload["window_open"] is False
    assert payload["force_ended"] is False
    assert payload["profile_entry_visible"] is True


def test_separate_open_and_reserve_limiters_exist() -> None:
    assert ny.ny_gift_open_rate_limiter is not ny.ny_gift_reserve_rate_limiter


def test_admin_can_preview_ny_event_without_eligibility() -> None:
    admin = SimpleNamespace(is_admin=True)
    staff = SimpleNamespace(is_admin=False)
    assert ny.user_can_preview_ny_event(admin) is True
    assert ny.user_can_preview_ny_event(staff) is False
    assert ny.user_can_preview_ny_event(None) is False


if __name__ == "__main__":
    test_event_window_respects_active_and_dates()
    test_banner_visible_only_during_window_or_14_day_grace()
    test_banner_hidden_when_no_ends_at_and_inactive()
    test_force_ended_hides_banner_grace_and_profile_entry()
    test_resolve_user_state_matrix()
    test_no_stock_message_has_no_photo_wall()
    test_banner_grace_ends_at_offset()
    test_utc_iso_appends_z()
    test_serialize_settings_includes_banner_until_and_z()
    test_separate_open_and_reserve_limiters_exist()
    test_admin_can_preview_ny_event_without_eligibility()
    print("ok")
