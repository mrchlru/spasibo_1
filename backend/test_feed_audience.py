"""Юнит-тесты аудитории новостей ленты (без БД)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import feed_post_service as feed


def test_normalize_feed_audience() -> None:
    assert feed.normalize_feed_audience(None) == "all"
    assert feed.normalize_feed_audience("ny_eligible") == "ny_eligible"
    try:
        feed.normalize_feed_audience("city")
    except ValueError:
        pass
    else:
        raise AssertionError("ожидали ValueError для неизвестной аудитории")


def test_ny_news_hidden_from_outsider() -> None:
    post = SimpleNamespace(
        is_published=True,
        audience="ny_eligible",
        created_by_user_id=10,
    )
    outsider = SimpleNamespace(id=2, is_admin=False, can_publish_feed_posts=False)
    eligible = SimpleNamespace(id=3, is_admin=False, can_publish_feed_posts=False)
    admin = SimpleNamespace(id=4, is_admin=True, can_publish_feed_posts=False)

    async def _run() -> None:
        assert await feed.user_can_view_feed_post(
            None, post, outsider, viewer_is_ny_eligible=False
        ) is False
        assert await feed.user_can_view_feed_post(
            None, post, eligible, viewer_is_ny_eligible=True
        ) is True
        assert await feed.user_can_view_feed_post(
            None, post, admin, viewer_is_ny_eligible=False
        ) is True

    asyncio.run(_run())


def test_public_news_visible_to_everyone() -> None:
    post = SimpleNamespace(
        is_published=True,
        audience="all",
        created_by_user_id=10,
    )
    outsider = SimpleNamespace(id=2, is_admin=False, can_publish_feed_posts=False)

    async def _run() -> None:
        assert await feed.user_can_view_feed_post(
            None, post, outsider, viewer_is_ny_eligible=False
        ) is True

    asyncio.run(_run())


if __name__ == "__main__":
    test_normalize_feed_audience()
    test_ny_news_hidden_from_outsider()
    test_public_news_visible_to_everyone()
    print("ok")
