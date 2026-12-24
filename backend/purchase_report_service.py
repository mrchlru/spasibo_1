"""Отчёт по покупкам магазина: детализация, сводка товаров и месяцы."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

import models

_MSK = ZoneInfo("Europe/Moscow")
_PRICE_SAVED = "сохранено при покупке"
_PRICE_LOCAL = "резерв локального подарка"
_PRICE_CURRENT = "текущая цена товара (историческая не хранилась)"


async def build_purchase_report(db: AsyncSession) -> dict[str, Any]:
    """Собирает детализацию и сводки покупок за всё время."""
    rows = await _load_purchase_rows(db)
    successful = [row for row in rows if row["counts_in_summary"]]
    return {
        "totals": _build_totals(rows, successful),
        "items": _build_item_summary(successful),
        "months": _build_month_summary(successful),
        "items_by_month": _build_item_month_summary(successful),
        "details": rows,
        "price_note": (
            "Для старых обычных покупок точная сумма списания не хранилась: "
            "в отчёте указана текущая цена товара и источник цены."
        ),
    }


def detail_export_rows(report: dict[str, Any]) -> list[dict[str, object]]:
    """Строки листа детализации для Excel."""
    return [
        {
            "ID покупки": row["purchase_id"],
            "Дата (МСК)": row["purchased_at_msk"],
            "Месяц": row["month"],
            "ID пользователя": row["user_id"],
            "Покупатель": row["user_name"],
            "Отдел": row["department"],
            "Должность": row["position"],
            "ID товара": row["item_id"],
            "Товар": row["item_name"],
            "Тип": row["purchase_type"],
            "Статус": row["status"],
            "Спасибки": row["spasibo"],
            "Источник цены": row["price_source"],
            "В сводке": "да" if row["counts_in_summary"] else "нет",
        }
        for row in report["details"]
    ]


def item_export_rows(report: dict[str, Any]) -> list[dict[str, object]]:
    """Строки сводки по товарам."""
    return [
        {
            "ID товара": row["item_id"],
            "Товар": row["item_name"],
            "Покупок": row["purchase_count"],
            "Спасибок": row["spasibo_total"],
            "Покупателей": row["buyers_count"],
            "Текущая цена": row["current_price"],
        }
        for row in report["items"]
    ]


def month_export_rows(report: dict[str, Any]) -> list[dict[str, object]]:
    """Строки помесячной сводки."""
    return [
        {
            "Месяц": row["month"],
            "Покупок": row["purchase_count"],
            "Спасибок": row["spasibo_total"],
            "Покупателей": row["buyers_count"],
            "Товаров": row["items_count"],
        }
        for row in report["months"]
    ]


def item_month_export_rows(report: dict[str, Any]) -> list[dict[str, object]]:
    """Строки сводки товаров по месяцам."""
    return [
        {
            "Месяц": row["month"],
            "ID товара": row["item_id"],
            "Товар": row["item_name"],
            "Покупок": row["purchase_count"],
            "Спасибок": row["spasibo_total"],
        }
        for row in report["items_by_month"]
    ]


async def _load_purchase_rows(db: AsyncSession) -> list[dict[str, Any]]:
    """Загружает покупки вместе с локальными статусами."""
    purchases = (
        await db.execute(
            select(models.Purchase)
            .options(
                selectinload(models.Purchase.user),
                selectinload(models.Purchase.item),
            )
            .order_by(models.Purchase.timestamp.desc(), models.Purchase.id.desc())
        )
    ).scalars().all()
    local_rows = (await db.execute(select(models.LocalGift))).scalars().all()
    local_by_purchase = {row.purchase_id: row for row in local_rows}

    result: list[dict[str, Any]] = []
    for purchase in purchases:
        result.append(_serialize_purchase(purchase, local_by_purchase.get(purchase.id)))
    return result


def _serialize_purchase(
    purchase: models.Purchase,
    local_gift: models.LocalGift | None,
) -> dict[str, Any]:
    """Превращает покупку в строку отчёта."""
    user = purchase.user
    item = purchase.item
    spasibo, price_source = _resolve_price(purchase, item, local_gift)
    purchase_type, status, counts_in_summary = _resolve_type_and_status(item, local_gift)
    purchased_at = purchase.timestamp or datetime.utcnow()
    purchased_msk = _as_moscow(purchased_at)
    return {
        "purchase_id": purchase.id,
        "purchased_at_msk": purchased_msk.strftime("%Y-%m-%d %H:%M"),
        "month": purchased_msk.strftime("%Y-%m"),
        "user_id": purchase.user_id,
        "user_name": _display_name(user),
        "department": (user.department if user else "") or "",
        "position": (user.position if user else "") or "",
        "item_id": purchase.item_id,
        "item_name": item.name if item else "—",
        "purchase_type": purchase_type,
        "status": status,
        "spasibo": spasibo,
        "price_source": price_source,
        "counts_in_summary": counts_in_summary,
        "current_price": item.price if item else 0,
    }


def _resolve_price(
    purchase: models.Purchase,
    item: models.MarketItem | None,
    local_gift: models.LocalGift | None,
) -> tuple[int, str]:
    """Возвращает сумму спасибок и источник этой суммы."""
    if purchase.price_paid is not None:
        return int(purchase.price_paid), _PRICE_SAVED
    if local_gift is not None:
        return int(local_gift.reserved_amount), _PRICE_LOCAL
    return int(item.price if item else 0), _PRICE_CURRENT


def _resolve_type_and_status(
    item: models.MarketItem | None,
    local_gift: models.LocalGift | None,
) -> tuple[str, str, bool]:
    """Тип покупки, статус и флаг учёта в сводке."""
    if local_gift is not None:
        status = local_gift.status or "pending"
        return "локальная", status, status == "approved"
    if item is not None and item.is_shared_gift:
        return "совместная", "completed", True
    return "обычная", "completed", True


def _build_totals(
    rows: list[dict[str, Any]],
    successful: list[dict[str, Any]],
) -> dict[str, int]:
    """Итоги за всё время."""
    return {
        "purchases_total": len(rows),
        "purchases_counted": len(successful),
        "spasibo_total": sum(int(row["spasibo"]) for row in successful),
        "buyers_count": len({row["user_id"] for row in successful}),
        "items_count": len({row["item_id"] for row in successful}),
        "historical_price_rows": sum(
            1 for row in successful if row["price_source"] == _PRICE_CURRENT
        ),
    }


def _build_item_summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Сводка: сколько каких товаров купили и на сколько спасибок."""
    grouped: dict[int, dict[str, Any]] = {}
    buyers: dict[int, set[int]] = defaultdict(set)
    for row in rows:
        item_id = int(row["item_id"])
        current = grouped.setdefault(
            item_id,
            {
                "item_id": item_id,
                "item_name": row["item_name"],
                "purchase_count": 0,
                "spasibo_total": 0,
                "buyers_count": 0,
                "current_price": row["current_price"],
            },
        )
        current["purchase_count"] += 1
        current["spasibo_total"] += int(row["spasibo"])
        buyers[item_id].add(int(row["user_id"]))
    for item_id, item in grouped.items():
        item["buyers_count"] = len(buyers[item_id])
    return sorted(
        grouped.values(),
        key=lambda item: (-int(item["purchase_count"]), str(item["item_name"])),
    )


def _build_month_summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Помесячная сводка покупок."""
    grouped: dict[str, dict[str, Any]] = {}
    buyers: dict[str, set[int]] = defaultdict(set)
    items: dict[str, set[int]] = defaultdict(set)
    for row in rows:
        month = str(row["month"])
        current = grouped.setdefault(
            month,
            {
                "month": month,
                "purchase_count": 0,
                "spasibo_total": 0,
                "buyers_count": 0,
                "items_count": 0,
            },
        )
        current["purchase_count"] += 1
        current["spasibo_total"] += int(row["spasibo"])
        buyers[month].add(int(row["user_id"]))
        items[month].add(int(row["item_id"]))
    for month, item in grouped.items():
        item["buyers_count"] = len(buyers[month])
        item["items_count"] = len(items[month])
    return sorted(grouped.values(), key=lambda item: str(item["month"]), reverse=True)


def _build_item_month_summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Сводка товаров внутри каждого месяца."""
    grouped: dict[tuple[str, int], dict[str, Any]] = {}
    for row in rows:
        key = (str(row["month"]), int(row["item_id"]))
        current = grouped.setdefault(
            key,
            {
                "month": key[0],
                "item_id": key[1],
                "item_name": row["item_name"],
                "purchase_count": 0,
                "spasibo_total": 0,
            },
        )
        current["purchase_count"] += 1
        current["spasibo_total"] += int(row["spasibo"])
    return sorted(
        grouped.values(),
        key=lambda item: (str(item["month"]), int(item["purchase_count"])),
        reverse=True,
    )


def _as_moscow(value: datetime) -> datetime:
    """Переводит naive UTC во время Москвы."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=ZoneInfo("UTC"))
    return value.astimezone(_MSK)


def _display_name(user: models.User | None) -> str:
    """Имя покупателя для отчёта."""
    if user is None:
        return "—"
    return f"{user.first_name or ''} {user.last_name or ''}".strip() or f"#{user.id}"
