import io
import zipfile
import json
import uuid
import math 
import re
import logging
import traceback
import asyncio
from types import SimpleNamespace

import httpx
from typing import Optional
from datetime import datetime
from sqlalchemy.orm import selectinload, aliased
from sqlalchemy import select, func, update, delete, extract, and_
import random
import bot
import config
from sqlalchemy.ext.asyncio import AsyncSession
import models, schemas
from config import settings
from bot import (
    send_telegram_message,
    escape_html,
    classify_telegram_error,
    classify_smtp_error,
    human_delivery_reason,
    is_permanent_telegram_error,
    safe_admin_notify,
)
from email_service import send_email, is_valid_email, build_broadcast_email_content
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from dateutil.relativedelta import relativedelta
from sqlalchemy import or_, text
from redis_cache import redis_cache

logger = logging.getLogger(__name__)

_TRANSFER_LIMIT_TZ = ZoneInfo("Europe/Moscow")


async def _run_transfer_side_effects(
    *,
    receiver_telegram_id: int | None,
    telegram_message: str,
    receiver_id: int,
    notification_title: str,
    notification_message: str,
    notification_id: int,
) -> None:
    """Telegram, push и инвалидация кеша — не блокируют ответ API перевода."""
    if receiver_telegram_id is not None and receiver_telegram_id >= 0:
        try:
            await send_telegram_message(chat_id=receiver_telegram_id, text=telegram_message)
        except Exception as exc:
            logger.warning(
                "Telegram-уведомление о спасибке не отправлено (user %s): %s",
                receiver_telegram_id,
                exc,
            )

    try:
        from database import AsyncSessionLocal
        from push_service import send_user_push

        async with AsyncSessionLocal() as db:
            await send_user_push(
                db,
                receiver_id,
                title=notification_title,
                body=notification_message,
                url="/?panel=notifications",
                tag=f"spasibo-transfer-{notification_id}",
            )
            await db.commit()
    except Exception as exc:
        logger.warning("Push после спасибки для user_id=%s не отправлен: %s", receiver_id, exc)

    await _invalidate_feed_and_leaderboard("перевод спасибки")


def _schedule_transfer_side_effects(**kwargs: object) -> None:
    """Запускает побочные эффекты перевода в фоне."""
    task = asyncio.create_task(_run_transfer_side_effects(**kwargs))

    def _log_failure(done_task: asyncio.Task) -> None:
        if done_task.cancelled():
            return
        try:
            done_task.result()
        except Exception:
            logger.exception("Фоновая обработка перевода спасибки завершилась с ошибкой")

    task.add_done_callback(_log_failure)


async def _create_notification(
    db: AsyncSession,
    user_id: int,
    type: str,
    title: str,
    message: str,
    *,
    click_url: str | None = None,
    push_tag: str | None = None,
) -> None:
    """Сохраняет уведомление в БД и отправляет Web Push при наличии подписки."""
    try:
        notification = models.Notification(
            user_id=user_id,
            type=type,
            title=title,
            message=message,
        )
        db.add(notification)
        await db.flush()
    except Exception as e:
        logger.warning("Не удалось создать уведомление для user_id=%s: %s", user_id, e)
        return

    try:
        from push_service import send_user_push

        await send_user_push(
            db,
            user_id,
            title=title,
            body=message,
            url=click_url or "/",
            tag=push_tag or f"spasibo-{type}-{notification.id}",
        )
    except Exception as e:
        logger.warning("Web Push для user_id=%s не отправлен: %s", user_id, e)


# --- УТИЛИТЫ ДЛЯ РАБОТЫ С ПАРОЛЯМИ ---
def _get_password_context():
    """Создает и возвращает контекст для работы с паролями."""
    from passlib.context import CryptContext
    return CryptContext(schemes=["bcrypt"], deprecated="auto")

def get_password_hash(password: str) -> str:
    """
    Создает хеш пароля с обрезкой до 72 байт (ограничение bcrypt).
    
    Args:
        password: Пароль для хеширования
        
    Returns:
        Хеш пароля
    """
    # Bcrypt имеет ограничение на длину пароля в 72 байта
    # Обрезаем пароль до 72 байт перед хешированием
    if isinstance(password, str):
        password_bytes = password.encode('utf-8')
        if len(password_bytes) > 72:
            password_bytes = password_bytes[:72]
            password = password_bytes.decode('utf-8', errors='ignore')
    
    pwd_context = _get_password_context()
    return pwd_context.hash(password)

def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    Проверяет пароль с обрезкой до 72 байт (ограничение bcrypt).
    
    Args:
        plain_password: Пароль в открытом виде
        hashed_password: Хеш пароля для проверки
        
    Returns:
        True если пароль верный, False в противном случае
    """
    # Обрезаем пароль до 72 байт перед проверкой
    if isinstance(plain_password, str):
        password_bytes = plain_password.encode('utf-8')
        if len(password_bytes) > 72:
            password_bytes = password_bytes[:72]
            plain_password = password_bytes.decode('utf-8', errors='ignore')
    
    pwd_context = _get_password_context()
    return pwd_context.verify(plain_password, hashed_password)

def _transfer_limit_calendar_date() -> date:
    """Календарная дата (Europe/Moscow) для дневного лимита переводов «спасибок»."""
    return datetime.now(_TRANSFER_LIMIT_TZ).date()


def _should_reset_daily_transfer(user: models.User) -> bool:
    """Проверяет, нужно ли сбросить daily_transfer_count (новый календарный день)."""
    today = _transfer_limit_calendar_date()
    stored = user.daily_transfer_count_for_date
    return stored is None or stored != today


async def _reset_daily_transfer_if_needed(db: AsyncSession, user: models.User) -> None:
    """Сбрасывает daily_transfer_count при наступлении нового календарного дня."""
    if user and _should_reset_daily_transfer(user):
        user.daily_transfer_count = 0
        user.daily_transfer_count_for_date = _transfer_limit_calendar_date()
        await db.commit()
        await db.refresh(user)


# Пользователи
async def get_user(db: AsyncSession, user_id: int):
    result = await db.execute(select(models.User).where(models.User.id == user_id))
    user = result.scalars().first()
    if user:
        await _reset_daily_transfer_if_needed(db, user)
    return user


async def get_user_by_telegram(db: AsyncSession, telegram_id: int):
    # Игнорируем анонимизированных пользователей (telegram_id < 0)
    result = await db.execute(
        select(models.User).where(
            models.User.telegram_id == telegram_id,
            models.User.telegram_id >= 0
        )
    )
    user = result.scalars().first()
    if user:
        await _reset_daily_transfer_if_needed(db, user)
    return user

async def create_user(db: AsyncSession, user: schemas.RegisterRequest):
    # Для веб-формата telegram_id может быть None
    user_telegram_id = None
    is_admin = False
    
    if user.telegram_id:
        try:
            user_telegram_id = int(user.telegram_id)
            # Проверяем, что telegram_id не отрицательный (зарезервировано для анонимизированных пользователей)
            if user_telegram_id < 0:
                raise ValueError("telegram_id не может быть отрицательным (зарезервировано для анонимизированных пользователей)")
            
            admin_ids_str = settings.TELEGRAM_ADMIN_IDS
            admin_ids = [int(id.strip()) for id in admin_ids_str.split(',')]
            is_admin = user_telegram_id in admin_ids
        except (ValueError, TypeError):
            # Если telegram_id не число или None, оставляем его как None
            user_telegram_id = None
    
    dob = None
    if user.date_of_birth and user.date_of_birth.strip():
        try: dob = date.fromisoformat(user.date_of_birth)
        except (ValueError, TypeError): dob = None

    db_user = models.User(
        telegram_id=user_telegram_id,
        first_name=user.first_name,
        last_name=user.last_name,
        position=user.position,
        department=user.department,
        username=user.username,
        is_admin=is_admin,
        telegram_photo_url=user.telegram_photo_url,
        phone_number=user.phone_number,
        date_of_birth=dob,
        email=user.email.strip() if user.email and user.email.strip() else None,
        last_login_date=date.today()
    )
    db.add(db_user)
    await db.commit()
    await db.refresh(db_user)

    try:
        import referral_service

        raw_ref = getattr(user, "referral_code", None)
        logger.info(
            "Реферал register attempt invitee=%s referral_code_present=%s",
            db_user.id,
            bool((raw_ref or "").strip()),
        )
        await referral_service.attribute_new_registration(
            db,
            invitee=db_user,
            referral_code=raw_ref,
        )
        await db.commit()
        await db.refresh(db_user)
    except Exception as e:
        logger.exception("Реферальная привязка при регистрации не удалась: %s", e)

    if db_user.telegram_id is None:
        try:
            await preassign_web_pending_credentials(db, db_user)
        except Exception as e:
            logger.exception("Предварительная выдача логина/пароля веб-заявке не удалась: %s", e)
    
    # Отправляем уведомление администраторам через Telegram (если настроено)
    try:
        if settings.TELEGRAM_CHAT_ID:
            user_info = (
                f"Новая заявка на регистрацию:\n\n"
                f"👤 Имя: {db_user.first_name or ''} {db_user.last_name or ''}\n"
                f"🏢 Подразделение: {db_user.department or ''}\n"
                f"💼 Должность: {db_user.position or ''}\n"
                f"📞 Телефон: {db_user.phone_number or 'не указан'}\n"
                f"📧 Email: {db_user.email or 'не указан'}\n"
                f"🎂 Дата рождения: {str(db_user.date_of_birth) if db_user.date_of_birth else 'не указана'}\n"
                f"🆔 Telegram ID: {db_user.telegram_id or 'не указан (веб-регистрация)'}"
            )

            # --- ИСПРАВЛЕННАЯ СТРУКТУРА КНОПОК ---
            keyboard = {
                "inline_keyboard": [
                    [
                        {"text": "✅ Принять", "callback_data": f"approve_{db_user.id}"},
                        {"text": "❌ Отказать", "callback_data": f"reject_{db_user.id}"}
                    ]
                ]
            }
            
            notify_result = await safe_admin_notify(
                chat_id=settings.TELEGRAM_CHAT_ID,
                text=user_info,
                reply_markup=keyboard,
                message_thread_id=settings.TELEGRAM_ADMIN_TOPIC_ID,
                parse_mode=None,
            )
            if not notify_result.get("ok"):
                logger.error(
                    "Не удалось отправить новую регистрацию в админ-чат: %s",
                    notify_result.get("error"),
                )
    except Exception as e:
        logger.exception("FAILED to send Telegram admin notification: %s", e)
    
    # Отправляем уведомление администраторам через Email (если настроено)
    try:
        from email_service import send_registration_notification_to_admins
        is_web_registration = db_user.telegram_id is None or db_user.telegram_id < 0
        await send_registration_notification_to_admins(
            user_email=db_user.email,
            user_name=f"{db_user.first_name or ''} {db_user.last_name or ''}".strip(),
            user_department=db_user.department or '',
            user_position=db_user.position or '',
            user_phone=db_user.phone_number or '',
            user_dob=str(db_user.date_of_birth) if db_user.date_of_birth else None,
            is_web_registration=is_web_registration
        )
    except Exception as e:
        print(f"FAILED to send email admin notification. Error: {e}")
    
    return db_user

async def get_users(db: AsyncSession):
    result = await db.execute(
        select(models.User).where(
            and_(
                models.User.status != 'deleted',
                models.User.status != 'rejected'
            )
        )
    )
    return result.scalars().all()

async def update_user_profile(db: AsyncSession, user_id: int, data: schemas.UserUpdate):
    user = await get_user(db, user_id)
    if not user:
        return None
    
    update_data = data.model_dump(exclude_unset=True)
    update_data.pop("date_of_birth", None)
    
    for key, value in update_data.items():
        setattr(user, key, value)
        
    await db.commit()
    await db.refresh(user)
    return user

# Транзакции
async def create_transaction(db: AsyncSession, tr: schemas.TransferRequest):
    import fair_play_service

    today = _transfer_limit_calendar_date()
    sender = await db.get(models.User, tr.sender_id)
    if not sender:
        raise ValueError("Отправитель не найден")

    fair_play_on = await fair_play_service.is_fair_play_enabled(db)
    if fair_play_on:
        fair_play_service.assert_sender_may_send(db, sender)

    if sender.daily_transfer_count_for_date is None or sender.daily_transfer_count_for_date != today:
        sender.daily_transfer_count = 0

    fixed_amount = 1
    daily_limit = (
        fair_play_service.get_effective_daily_limit(sender)
        if fair_play_on
        else 3
    )
    if daily_limit <= 0:
        raise ValueError("Отправка спасибок временно недоступна.")
    if sender.daily_transfer_count >= daily_limit:
        raise ValueError(
            f"Дневной лимит переводов исчерпан ({daily_limit} в день)"
        )

    receiver = await db.get(models.User, tr.receiver_id)
    if not receiver:
        raise ValueError("Получатель не найден")

    if fair_play_on:
        fair_play_service.assert_receiver_may_receive(receiver)
    
    sender.daily_transfer_count += 1
    if fair_play_on:
        fair_play_service.record_sender_weekly_usage(sender)
    sender.daily_transfer_count_for_date = today
    receiver.balance += fixed_amount
    sender.ticket_parts += 1
    
    db_tr = models.Transaction(
        sender_id=tr.sender_id,
        receiver_id=tr.receiver_id,
        amount=fixed_amount,
        message=tr.message
    )
    db.add(db_tr)
    sender_name = f"{sender.first_name or ''} {sender.last_name or ''}".strip()
    notification_title = "Вам начислена спасибка"
    notification_message = f"От: {sender_name}. Сообщение: {tr.message or '—'}"
    notification = models.Notification(
        user_id=receiver.id,
        type="transfer",
        title=notification_title,
        message=notification_message,
    )
    db.add(notification)
    fair_play_admin_payload = await fair_play_service.analyze_transfer(db, sender, receiver)
    try:
        import referral_service

        await referral_service.track_send_for_reactivation(db, sender)
    except Exception as e:
        logger.exception("Реферальный трекинг отправки user_id=%s: %s", sender.id, e)
    await db.commit()
    if fair_play_admin_payload:
        from fair_play_notification_service import schedule_fair_play_admin_notification

        schedule_fair_play_admin_notification(fair_play_admin_payload)
    await db.refresh(sender)
    await db.refresh(notification)

    telegram_message = (
        f"🎉 Вам начислена <b>1</b> спасибка!\n"
        f"От: <b>{escape_html(sender.first_name or '')} {escape_html(sender.last_name or '')}</b>\n"
        f"Сообщение: <i>{escape_html(tr.message or '')}</i>"
    )
    _schedule_transfer_side_effects(
        receiver_telegram_id=receiver.telegram_id,
        telegram_message=telegram_message,
        receiver_id=receiver.id,
        notification_title=notification_title,
        notification_message=notification_message,
        notification_id=notification.id,
    )

    return sender
    
# crud.py

async def get_feed(db: AsyncSession, days: int = 90, limit: int = 200):
    """
    Получает ленту транзакций за последние N дней с ограничением количества.
    По умолчанию: 90 дней, максимум 200 записей (новые первыми).
    """
    Sender = aliased(models.User, name='sender_user')
    Receiver = aliased(models.User, name='receiver_user')
    
    # Вычисляем дату начала периода
    cutoff_date = datetime.utcnow() - timedelta(days=days)

    stmt = (
        select(models.Transaction)
        .join(Sender, models.Transaction.sender_id == Sender.id)
        .join(Receiver, models.Transaction.receiver_id == Receiver.id)
        .options(
            selectinload(models.Transaction.sender),
            selectinload(models.Transaction.receiver)
        )
        .where(models.Transaction.timestamp >= cutoff_date)
        .order_by(models.Transaction.timestamp.desc())
        .limit(limit)
    )
    result = await db.execute(stmt)
    return result.scalars().all()

async def get_user_transactions(db: AsyncSession, user_id: int, days: int = 7):
    """
    Получает транзакции пользователя за последние N дней.
    По умолчанию: последняя неделя (7 дней).
    """
    Sender = aliased(models.User, name='sender_user')
    Receiver = aliased(models.User, name='receiver_user')
    
    # Вычисляем дату начала периода
    cutoff_date = datetime.utcnow() - timedelta(days=days)

    stmt = (
        select(models.Transaction)
        .join(Sender, models.Transaction.sender_id == Sender.id)
        .join(Receiver, models.Transaction.receiver_id == Receiver.id)
        .options(
            selectinload(models.Transaction.sender),
            selectinload(models.Transaction.receiver)
        )
        .where(
            and_(
                (models.Transaction.sender_id == user_id) | (models.Transaction.receiver_id == user_id),
                models.Transaction.timestamp >= cutoff_date
            )
        )
        .order_by(models.Transaction.timestamp.desc())
    )
    result = await db.execute(stmt)
    return result.scalars().all()

# Лидерборд
async def get_leaderboard_data(
    db: AsyncSession,
    period: str,
    leaderboard_type: str,
    *,
    offset: int = 0,
    limit: int = 100,
):
    """
    Универсальная функция для получения данных рейтинга.
    :param period: 'current_month', 'last_month', 'all_time'
    :param leaderboard_type: 'received' (получатели) или 'sent' (отправители)
    """
    
    # Определяем, по какому полю группировать
    group_by_field = "receiver_id" if leaderboard_type == 'received' else "sender_id"
    
    # Определяем временной промежуток
    start_date, end_date = None, None
    today = datetime.utcnow()
    
    if period == 'current_month':
        start_date = today.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end_date = today
    elif period == 'last_month':
        first_day_current_month = today.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end_date = first_day_current_month - timedelta(days=1)
        start_date = end_date.replace(day=1)
        end_date = end_date.replace(hour=23, minute=59, second=59) # Включаем весь последний день

    # Формируем запрос
    query = (
        select(
            models.User,
            func.sum(models.Transaction.amount).label("total_amount"),
        )
        .join(models.Transaction, models.User.id == getattr(models.Transaction, group_by_field))
        .where(models.User.status != 'deleted')  # Исключаем анонимизированных пользователей
        .group_by(models.User.id)
        .order_by(func.sum(models.Transaction.amount).desc())
        .offset(max(offset, 0))
        .limit(min(max(limit, 1), 100) + 1)
    )
    
    if start_date and end_date:
        query = query.where(models.Transaction.timestamp.between(start_date, end_date))

    result = await db.execute(query)
    leaderboard_data = result.all()

    # Pydantic ожидает total_received, адаптируем ответ
    return [{"user": user, "total_received": total_amount or 0} for user, total_amount in leaderboard_data]


async def get_user_rank(db: AsyncSession, user_id: int, period: str, leaderboard_type: str):
    """
    Определяет ранг, количество очков и общее число участников для конкретного пользователя.
    """
    group_by_field = "receiver_id" if leaderboard_type == 'received' else "sender_id"
    
    start_date, end_date = None, None
    today = datetime.utcnow()
    
    if period == 'current_month':
        start_date = today.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end_date = today
    elif period == 'last_month':
        first_day_current_month = today.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end_date = first_day_current_month - timedelta(days=1)
        start_date = end_date.replace(day=1)
        end_date = end_date.replace(hour=23, minute=59, second=59)

    time_filter = ""
    if start_date and end_date:
        # Форматируем даты для SQL-запроса
        start_str = start_date.strftime('%Y-%m-%d %H:%M:%S')
        end_str = end_date.strftime('%Y-%m-%d %H:%M:%S')
        time_filter = f"AND t.timestamp BETWEEN '{start_str}' AND '{end_str}'"

    # --- НАЧАЛО ИСПРАВЛЕНИЙ ---
    raw_sql = text(f"""
        WITH ranked_users AS (
            SELECT
                u.id as user_id,
                SUM(t.amount) as total_amount,
                RANK() OVER (ORDER BY SUM(t.amount) DESC) as rank
            FROM users u
            JOIN transactions t ON u.id = t.{group_by_field}
            WHERE u.status != 'deleted'
            {time_filter}
            GROUP BY u.id
        ),
        total_participants AS (
            SELECT COUNT(DISTINCT t.{group_by_field}) as count 
            FROM transactions t
            JOIN users u ON u.id = t.{group_by_field}
            WHERE u.status != 'deleted'
            {time_filter}
        )
        SELECT ru.rank, ru.total_amount, tp.count
        FROM ranked_users ru, total_participants tp
        WHERE ru.user_id = :user_id
    """)
    # --- КОНЕЦ ИСПРАВЛЕНИЙ ---

    result = await db.execute(raw_sql, {"user_id": user_id})
    user_rank_data = result.first()

    if not user_rank_data:
        time_filter_for_count = ""
        if start_date and end_date:
            start_str = start_date.strftime('%Y-%m-%d %H:%M:%S')
            end_str = end_date.strftime('%Y-%m-%d %H:%M:%S')
            time_filter_for_count = f"AND t.timestamp BETWEEN '{start_str}' AND '{end_str}'"
        
        total_participants_sql = text(f"""
            SELECT COUNT(DISTINCT t.{group_by_field}) as count 
            FROM transactions t
            JOIN users u ON u.id = t.{group_by_field}
            WHERE u.status != 'deleted'
            {time_filter_for_count}
        """)
        total_result = await db.execute(total_participants_sql)
        total_participants = total_result.scalar_one_or_none() or 0
        return {"rank": None, "total_received": 0, "total_participants": total_participants}

    return {
        "rank": user_rank_data.rank,
        "total_received": user_rank_data.total_amount,
        "total_participants": user_rank_data.count
    }

# Маркет
async def get_market_items(db: AsyncSession):
    # Теперь можно просто вернуть объекты SQLAlchemy,
    # Pydantic сам преобразует их согласно response_model в роутере.
    result = await db.execute(
        select(models.MarketItem)
        .options(selectinload(models.MarketItem.codes))
    )
    return result.scalars().all()

async def get_active_items(db: AsyncSession, include_codes: bool = False):
    """Возвращает список всех активных товаров с корректно посчитанным остатком.

    Раньше для каждого товара через ``selectinload`` вытягивались все его коды
    (включая выданные), а остаток считался в Python циклом. На больших объёмах
    кодов это давало многосекундную задержку при открытии вкладки «Магазин».

    Теперь количество доступных (не выданных) кодов считается одним SQL-агрегатом,
    а связанная коллекция ``codes`` подгружается только когда это явно запрошено
    (например, в админ-панели). Публичная вкладка «Магазин» при этом получает
    компактный ответ без выгрузки самих кодов.
    """

    available_codes_subq = (
        select(
            models.ItemCode.market_item_id.label("item_id"),
            func.count(models.ItemCode.id).label("available_count"),
        )
        .where(models.ItemCode.is_issued.is_(False))
        .group_by(models.ItemCode.market_item_id)
        .subquery()
    )

    stmt = (
        select(models.MarketItem, available_codes_subq.c.available_count)
        .outerjoin(
            available_codes_subq,
            available_codes_subq.c.item_id == models.MarketItem.id,
        )
        .where(models.MarketItem.is_archived == False)
    )
    if include_codes:
        stmt = stmt.options(selectinload(models.MarketItem.codes))

    result = await db.execute(stmt)

    items: list[models.MarketItem] = []
    for item, available_count in result.all():
        if item.is_auto_issuance:
            item.stock = int(available_count or 0)
        elif item.is_local_purchase:
            # Локальные подарки не используют коды; если админ не задал остаток —
            # считаем товар «безлимитным», но не перезаписываем явное значение из БД.
            if item.stock is None or item.stock <= 0:
                item.stock = 999999
        items.append(item)

    from market_item_order_service import sort_active_market_items

    return sort_active_market_items(items)
    
async def create_market_item(db: AsyncSession, item: schemas.MarketItemCreate):
    db_item = models.MarketItem(**item.model_dump())
    db.add(db_item)
    await db.commit()
    await db.refresh(db_item)
    
    return {
        "id": db_item.id, "name": db_item.name, "description": db_item.description,
        "price": db_item.price, "stock": db_item.stock,
    }
    
# --- Функция восстановления товара ---

async def admin_restore_market_item(db: AsyncSession, item_id: int):
    """Восстанавливает товар из архива."""
    # Находим товар по его ID с загрузкой связанных кодов
    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(models.MarketItem)
        .options(selectinload(models.MarketItem.codes))
        .where(models.MarketItem.id == item_id)
    )
    db_item = result.scalar_one_or_none()
    
    if not db_item:
        # Если товар не найден, выходим
        return None
    
    # Меняем флаг "is_archived" обратно на False
    db_item.is_archived = False
    
    # Сохраняем изменения в базе данных
    await db.commit()
    await db.refresh(db_item)
    await _invalidate_market_cache(f"восстановление товара {item_id}")
    
    # Возвращаем восстановленный товар
    return db_item

# --- КОНЕЦ БЛОКА ---

async def list_purchases_for_user(
    db: AsyncSession,
    user_id: int,
) -> list[dict]:
    """История покупок пользователя с данными о выдаче."""
    result = await db.execute(
        select(models.Purchase, models.MarketItem, models.ItemCode)
        .join(models.MarketItem, models.MarketItem.id == models.Purchase.item_id)
        .outerjoin(
            models.ItemCode,
            models.ItemCode.purchase_id == models.Purchase.id,
        )
        .where(models.Purchase.user_id == user_id)
        .order_by(models.Purchase.timestamp.desc(), models.Purchase.id.desc())
    )
    rows = result.all()
    items: list[dict] = []
    for purchase, market_item, item_code in rows:
        issued = item_code.code_value if item_code is not None else None
        if issued is None and market_item.is_auto_issuance:
            fallback = (
                await db.execute(
                    select(models.ItemCode)
                    .where(
                        models.ItemCode.market_item_id == market_item.id,
                        models.ItemCode.issued_to_user_id == user_id,
                        models.ItemCode.is_issued == True,  # noqa: E712
                    )
                    .order_by(models.ItemCode.id.desc())
                    .limit(1)
                )
            ).scalars().first()
            if fallback is not None:
                issued = fallback.code_value
        items.append(
            {
                "id": purchase.id,
                "purchased_at": purchase.timestamp,
                "item_id": market_item.id,
                "item_name": market_item.name,
                "image_url": market_item.image_url,
                "price": market_item.price,
                "is_auto_issuance": bool(market_item.is_auto_issuance),
                "issued_code": issued,
                "delivery_instructions": market_item.description,
            }
        )
    return items


async def create_purchase(
    db: AsyncSession,
    pr: schemas.PurchaseRequest,
    buyer: models.User,
):
    """Создаёт покупку для уже авторизованного пользователя."""
    issued_code_value = None
    item = await db.get(models.MarketItem, pr.item_id)
    # Покупатель — из сессии; подгружаем заново в текущей сессии БД.
    user = await db.get(models.User, buyer.id)

    if not item or not user:
        raise ValueError("Товар или пользователь не найдены")
    if user.balance < item.price:
        raise ValueError("Недостаточно средств")
    
    # Проверяем, что товар не является совместным подарком
    if item.is_shared_gift:
        raise ValueError("Для совместных подарков используйте специальный API")
    
    # Проверяем, что товар не является локальным подарком
    if item.is_local_purchase:
        raise ValueError("Для локальных покупок используйте специальный API")

    if item.is_auto_issuance:
        # Используем with_for_update(skip_locked=True) для предотвращения блокировок
        stmt = (
            select(models.ItemCode)
            .where(models.ItemCode.market_item_id == item.id, models.ItemCode.is_issued == False)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        result = await db.execute(stmt)
        code_to_issue = result.scalars().first()
        if not code_to_issue:
            raise ValueError("Товар закончился (нет доступных кодов)")
        user.balance -= item.price
        code_to_issue.is_issued = True
        code_to_issue.issued_to_user_id = user.id
        issued_code_value = code_to_issue.code_value
    else:
        if item.stock <= 0:
            raise ValueError("Товар закончился")
        user.balance -= item.price
        item.stock -= 1

    db_purchase = models.Purchase(user_id=user.id, item_id=pr.item_id, price_paid=item.price)
    db.add(db_purchase)
    if 'code_to_issue' in locals() and code_to_issue:
        await db.flush()
        code_to_issue.purchase_id = db_purchase.id

    # Сохраняем данные перед отправкой уведомлений
    await db.commit()
    await _invalidate_market_cache(f"покупка товара {pr.item_id}")
    await _invalidate_feed_and_leaderboard(f"покупка товара {pr.item_id}")

    # Сохраняем данные для уведомлений перед отправкой
    item_name = item.name
    user_telegram_id = user.telegram_id
    user_first_name = user.first_name
    user_last_name = user.last_name
    user_username = user.username
    user_position = user.position
    user_phone_number = user.phone_number
    user_balance = user.balance
    item_price = item.price

    # --- ФИНАЛЬНАЯ ВЕРСИЯ УВЕДОМЛЕНИЙ ---
    # Отправляем уведомления ПОСЛЕ commit, чтобы не блокировать транзакцию
    try:
        # Уведомление для администратора
        admin_message = (
            f"🛍️ <b>Новая покупка в магазине!</b>\n\n"
            f"👤 <b>Пользователь:</b> {escape_html(user_first_name or '')} (@{escape_html(user_username or str(user_telegram_id))})\n"
            f"📞 <b>Телефон:</b> {escape_html(user_phone_number or 'не указан')}\n"
        )
        admin_message += (
            f"💼 <b>Должность:</b> {escape_html(user_position or '')}\n\n"
            f"🎁 <b>Товар:</b> {escape_html(item_name)}\n"
            f"💰 <b>Стоимость:</b> {item_price} спасибок"
        )
        if issued_code_value:
            admin_message += (
                f"\n\n✨ <b>Товар с автовыдачей</b>\n"
                f"🔑 <b>Выданный код:</b> <code>{escape_html(issued_code_value)}</code>"
            )
        admin_message += f"\n\n📉 <b>Новый баланс пользователя:</b> {user_balance} спасибок"

        await safe_admin_notify(
            chat_id=settings.TELEGRAM_CHAT_ID,
            text=admin_message,
            message_thread_id=settings.TELEGRAM_PURCHASE_TOPIC_ID,
        )

        # Уведомление в Telegram — только если есть telegram_id
        if user_telegram_id:
            user_message = f"🎉 Поздравляем с покупкой \"{escape_html(item_name)}\"!"
            if issued_code_value:
                user_message += (
                    f"\n\nВаш уникальный код/ссылка:\n"
                    f"<code>{escape_html(issued_code_value)}</code>"
                )
            await send_telegram_message(chat_id=user_telegram_id, text=user_message)

    except Exception as e:
        print(f"Could not send notification. Error: {e}")

    # Email: пользователю (подтверждение + код) и админам
    try:
        from email_service import (
            send_purchase_confirmation_to_user,
            send_purchase_notification_to_admins,
        )
        user_name_display = (
            f"{user_first_name or ''} {user_last_name or ''}".strip()
            or (str(user_telegram_id) if user_telegram_id else f"id:{user.id}")
        )
        if user.email:
            await send_purchase_confirmation_to_user(
                to_email=user.email,
                user_name=user_name_display,
                item_name=item_name,
                amount=item_price,
                issued_code=issued_code_value,
                purchase_type="regular",
            )
        await send_purchase_notification_to_admins(
            purchase_type="regular",
            user_name=user_name_display,
            user_phone=user_phone_number or "",
            user_email=user.email,
            item_name=item_name,
            amount=item_price,
            issued_code=issued_code_value,
        )
    except Exception as e:
        print(f"Could not send purchase email notifications. Error: {e}")

    notif_msg = f'Вы приобрели "{item_name}"'
    if issued_code_value:
        notif_msg += f"\n[code]{issued_code_value}[/code]"
    await _create_notification(
        db, user.id, "purchase", "Покупка совершена", notif_msg,
        click_url="/?panel=notifications",
    )
    await db.commit()

    return {"new_balance": user.balance, "issued_code": issued_code_value}

async def create_local_gift(
    db: AsyncSession,
    pr: schemas.LocalGiftRequest,
    buyer: models.User,
):
    """Создаёт локальный подарок с резервированием спасибок."""
    item = await db.get(models.MarketItem, pr.item_id)
    user = await db.get(models.User, buyer.id)

    if not item or not user:
        raise ValueError("Товар или пользователь не найдены")
    
    if not item.is_local_purchase:
        raise ValueError("Этот товар не является локальным подарком")
    
    # Проверяем доступный баланс (баланс - зарезервированные средства)
    available_balance = user.balance - (user.reserved_balance or 0)
    if available_balance < item.price:
        raise ValueError("Недостаточно средств")
    
    # Резервируем спасибки
    if user.reserved_balance is None:
        user.reserved_balance = 0
    user.reserved_balance += item.price
    
    # Создаем запись о покупке
    db_purchase = models.Purchase(user_id=user.id, item_id=pr.item_id, price_paid=item.price)
    db.add(db_purchase)
    await db.flush()  # Получаем ID покупки
    
    # Создаем запись о локальном подарке
    local_purchase = models.LocalGift(
        user_id=user.id,
        item_id=pr.item_id,
        purchase_id=db_purchase.id,
        city=pr.city,
        website_url=pr.website_url,
        status='pending',
        reserved_amount=item.price
    )
    db.add(local_purchase)
    await db.flush()
    
    # Отправляем уведомление администраторам
    try:
        admin_message = (
            f"🛍️ <b>Новый локальный подарок!</b>\n\n"
            f"👤 <b>Пользователь:</b> {escape_html(user.first_name or '')} {escape_html(user.last_name or '')}\n"
            f"📱 <b>Telegram:</b> @{escape_html(user.username or str(user.telegram_id))}\n"
            f"📞 <b>Телефон:</b> {escape_html(user.phone_number or 'не указан')}\n"
        )
        admin_message += (
            f"💼 <b>Должность:</b> {escape_html(user.position or '')}\n"
            f"🏢 <b>Подразделение:</b> {escape_html(user.department or '')}\n\n"
            f"🎁 <b>Товар:</b> {escape_html(item.name)}\n"
            f"💰 <b>Стоимость:</b> {item.price} спасибок\n"
            f"🏙️ <b>Город:</b> {escape_html(pr.city)}\n"
            f"🔗 <b>Ссылка:</b> {escape_html(pr.website_url)}\n\n"
            f"📉 <b>Баланс пользователя:</b> {user.balance} спасибок\n"
            f"🔒 <b>Зарезервировано:</b> {user.reserved_balance} спасибок"
        )
        
        reply_markup = {
            "inline_keyboard": [
                [
                    {
                        "text": "✅ Принять",
                        "callback_data": f"approve_local_purchase_{local_purchase.id}"
                    },
                    {
                        "text": "❌ Отказать",
                        "callback_data": f"reject_local_purchase_{local_purchase.id}"
                    }
                ]
            ]
        }
        
        await safe_admin_notify(
            chat_id=settings.TELEGRAM_CHAT_ID,
            text=admin_message,
            reply_markup=reply_markup,
            message_thread_id=settings.TELEGRAM_PURCHASE_TOPIC_ID,
        )
    except Exception as e:
        logger.exception("Could not send admin notification (local gift): %s", e)
    
    # Отправляем уведомление пользователю
    try:
        user_message = (
            f"🛍️ <b>Ваша заявка на локальный подарок принята!</b>\n\n"
            f"🎁 <b>Товар:</b> {escape_html(item.name)}\n"
            f"🏙️ <b>Город:</b> {escape_html(pr.city)}\n"
            f"🔗 <b>Ссылка:</b> {escape_html(pr.website_url)}\n\n"
            f"💰 <b>Зарезервировано:</b> {item.price} спасибок\n\n"
            f"⏳ Ожидайте решения администратора"
        )
        
        if user.telegram_id and user.telegram_id >= 0:
            await send_telegram_message(chat_id=user.telegram_id, text=user_message)
    except Exception as e:
        print(f"Could not send user notification. Error: {e}")

    # Email админам о новой заявке на локальный подарок
    try:
        from email_service import send_purchase_notification_to_admins
        user_name_display = f"{user.first_name or ''} {user.last_name or ''}".strip()
        await send_purchase_notification_to_admins(
            purchase_type="local",
            user_name=user_name_display,
            user_phone=user.phone_number or "",
            user_email=user.email,
            item_name=item.name,
            amount=item.price,
            extra_info=f"Город: {pr.city}. Ссылка: {pr.website_url}. Статус: ожидает согласования.",
        )
    except Exception as e:
        print(f"Could not send local gift email to admins. Error: {e}")

    await _create_notification(
        db, user.id, "purchase",
        "Заявка на локальный подарок принята",
        f'Товар: "{item.name}", город: {pr.city}. Ожидайте решения администратора.',
    )

    await db.commit()
    await _invalidate_feed_and_leaderboard("локальный подарок")

    return {
        "new_balance": user.balance,
        "reserved_balance": user.reserved_balance,
        "local_purchase_id": local_purchase.id
    }

async def process_local_gift_approval(db: AsyncSession, local_purchase_id: int, action: str):
    """Обрабатывает принятие или отказ в локальном подарке"""
    local_purchase = await db.get(models.LocalGift, local_purchase_id)
    if not local_purchase:
        raise ValueError("Локальный подарок не найден")
    
    if local_purchase.status != 'pending':
        return None  # Уже обработано
    
    user = await db.get(models.User, local_purchase.user_id)
    item = await db.get(models.MarketItem, local_purchase.item_id)
    
    if not user or not item:
        raise ValueError("Пользователь или товар не найдены")
    
    if action == 'approve':
        # Списываем зарезервированные спасибки
        if user.reserved_balance is None:
            user.reserved_balance = 0
        user.reserved_balance -= local_purchase.reserved_amount
        user.balance -= local_purchase.reserved_amount
        local_purchase.status = 'approved'
        
        # Уведомление пользователю
        user_message = (
            f"✅ <b>Ваш локальный подарок одобрен!</b>\n\n"
            f"🎁 <b>Товар:</b> {escape_html(item.name)}\n"
            f"💰 <b>Списано:</b> {local_purchase.reserved_amount} спасибок\n\n"
            f"📉 <b>Ваш баланс:</b> {user.balance} спасибок"
        )
        
    elif action == 'reject':
        # Возвращаем зарезервированные спасибки (не списываем баланс)
        if user.reserved_balance is None:
            user.reserved_balance = 0
        user.reserved_balance -= local_purchase.reserved_amount
        local_purchase.status = 'rejected'
        
        # Уведомление пользователю
        user_message = (
            f"❌ <b>Ваш локальный подарок отклонен</b>\n\n"
            f"🎁 <b>Товар:</b> {escape_html(item.name)}\n"
            f"💰 <b>Возвращено:</b> {local_purchase.reserved_amount} спасибок\n\n"
            f"📉 <b>Ваш баланс:</b> {user.balance} спасибок\n"
            f"🔒 <b>Зарезервировано:</b> {user.reserved_balance} спасибок"
        )
    else:
        raise ValueError("Неверное действие")
    
    local_purchase.updated_at = datetime.utcnow()
    await db.commit()
    await _invalidate_feed_and_leaderboard("одобрение/отклонение локального подарка")

    # Отправляем уведомление пользователю
    try:
        if user.telegram_id and user.telegram_id >= 0:
            await send_telegram_message(chat_id=user.telegram_id, text=user_message)
    except Exception as e:
        print(f"Could not send user notification. Error: {e}")

    # Email пользователю и админам
    try:
        from email_service import (
            send_local_gift_status_to_user,
            send_purchase_notification_to_admins,
        )
        user_name_display = f"{user.first_name or ''} {user.last_name or ''}".strip()
        if user.email:
            await send_local_gift_status_to_user(
                to_email=user.email,
                user_name=user_name_display,
                item_name=item.name,
                amount=local_purchase.reserved_amount,
                approved=(action == "approve"),
            )
        if action == "approve":
            await send_purchase_notification_to_admins(
                purchase_type="local",
                user_name=user_name_display,
                user_phone=user.phone_number or "",
                user_email=user.email,
                item_name=item.name,
                amount=local_purchase.reserved_amount,
                extra_info="Локальный подарок одобрен, спасибки списаны.",
            )
    except Exception as e:
        print(f"Could not send local gift status emails. Error: {e}")

    if action == 'approve':
        await _create_notification(
            db, user.id, "purchase",
            "Локальный подарок одобрен",
            f'Товар: "{item.name}". Списано: {local_purchase.reserved_amount} спасибок.',
        )
    else:
        await _create_notification(
            db, user.id, "purchase",
            "Локальный подарок отклонён",
            f'Товар: "{item.name}". Возвращено: {local_purchase.reserved_amount} спасибок.',
        )
    await db.commit()

    return {"status": local_purchase.status, "user_balance": user.balance, "reserved_balance": user.reserved_balance}
    
# Админ
async def add_points_to_all_users(db: AsyncSession, amount: int):
    await db.execute(update(models.User).values(balance=models.User.balance + amount))
    await db.commit()
    await _invalidate_feed_and_leaderboard("начисление баллов всем")
    return True

# --- НАЧАЛО ИЗМЕНЕНИЙ: Добавляем новую функцию ---
async def add_tickets_to_all_users(db: AsyncSession, amount: int):
    """Начисляет указанное количество билетов для рулетки всем пользователям."""
    await db.execute(update(models.User).values(tickets=models.User.tickets + amount))
    await db.commit()
    return True
# --- КОНЕЦ ИЗМЕНЕНИЙ ---

async def reset_balances(db: AsyncSession):
    await db.execute(update(models.User).values(balance=0))
    await db.commit()
    return True

# --- CRUD ДЛЯ БАННЕРОВ ---

async def get_active_banners(db: AsyncSession):
    """Получает все активные баннеры."""
    result = await db.execute(
        select(models.Banner).where(models.Banner.is_active == True)
    )
    return result.scalars().all()

async def get_all_banners(db: AsyncSession):
    """Получает абсолютно все баннеры (для админки)."""
    result = await db.execute(select(models.Banner))
    return result.scalars().all()

async def create_banner(db: AsyncSession, banner: schemas.BannerCreate):
    """Создает новый баннер."""
    db_banner = models.Banner(**banner.model_dump())
    db.add(db_banner)
    await db.commit()
    await db.refresh(db_banner)
    return db_banner

async def update_banner(db: AsyncSession, banner_id: int, banner_data: schemas.BannerUpdate):
    """Обновляет баннер."""
    result = await db.execute(select(models.Banner).where(models.Banner.id == banner_id))
    db_banner = result.scalars().first()
    if not db_banner:
        return None
    
    for key, value in banner_data.model_dump(exclude_unset=True).items():
        setattr(db_banner, key, value)
        
    await db.commit()
    await db.refresh(db_banner)
    return db_banner

async def delete_banner(db: AsyncSession, banner_id: int):
    """Удаляет баннер."""
    result = await db.execute(select(models.Banner).where(models.Banner.id == banner_id))
    db_banner = result.scalars().first()
    if db_banner:
        await db.delete(db_banner)
        await db.commit()
        return True
    return False

# --- НОВЫЕ ФУНКЦИИ ДЛЯ АВТОМАТИЗАЦИИ ---
async def process_birthday_bonuses(db: AsyncSession):
    """Начисляет бонус ко дню рождения (делегирует в birthday_service)."""
    import birthday_service

    processed = await birthday_service.process_birthday_bonuses(db)
    await reset_ticket_parts(db)
    await reset_tickets(db)
    return processed

# --- ДОБАВЬТЕ ЭТУ НОВУЮ ФУНКЦИЮ В КОНЕЦ ФАЙЛА ---
async def _ensure_unique_login(db: AsyncSession, base_login: str, exclude_user_id: int) -> str:
    """
    Проверяет уникальность логина и добавляет суффикс, если логин уже занят.
    """
    login = base_login
    counter = 1
    
    while True:
        result = await db.execute(
            select(models.User).where(
                models.User.login == login,
                models.User.id != exclude_user_id
            )
        )
        existing_user = result.scalar_one_or_none()
        
        if not existing_user:
            return login
        
        # Если логин занят, добавляем суффикс
        login = f"{base_login}{counter}"
        counter += 1


async def preassign_web_pending_credentials(db: AsyncSession, user: models.User) -> None:
    """Для веб-заявки (без telegram_id): логин и пароль до одобрения; вход до approve запрещён."""
    if user.telegram_id is not None:
        return
    if user.login and user.password_hash:
        return
    base_login = generate_login_from_name(user.first_name, user.last_name, user.id)
    login = await _ensure_unique_login(db, base_login, user.id)
    plain = generate_random_password(12)
    user.login = login
    user.password_hash = get_password_hash(plain)
    user.password_plain = plain
    user.browser_auth_enabled = False
    await db.commit()
    await db.refresh(user)


async def update_user_status(db: AsyncSession, user_id: int, status: str):
    """Меняет статус заявки: при reject сбрасывает предварительные веб-учётки; при approve активирует вход и рассылает уведомления."""
    result = await db.execute(select(models.User).where(models.User.id == user_id))
    user = result.scalars().first()
    if not user:
        return None

    if status == "rejected":
        if user.status == "pending" and user.telegram_id is None:
            user.login = None
            user.password_hash = None
            user.password_plain = None
            user.browser_auth_enabled = False
        user.status = "rejected"
        await db.commit()
        await db.refresh(user)
        return user

    if status != "approved":
        user.status = status
        await db.commit()
        await db.refresh(user)
        return user

    is_tg_app = user.telegram_id is not None and user.telegram_id >= 0

    credentials_created_this_call = False
    if not user.login or not user.password_hash:
        base_login = generate_login_from_name(user.first_name, user.last_name, user.id)
        user.login = await _ensure_unique_login(db, base_login, user.id)
        plain_pw = generate_random_password(12)
        user.password_hash = get_password_hash(plain_pw)
        user.password_plain = plain_pw
        credentials_created_this_call = True

    user.browser_auth_enabled = True
    user.status = "approved"
    await db.commit()
    await db.refresh(user)

    try:
        import referral_service

        await referral_service.ensure_reward_after_approval(db, user)
        await db.commit()
        await db.refresh(user)
    except Exception as e:
        logger.exception("Реферальное начисление при одобрении user_id=%s: %s", user.id, e)

    login_name = user.login
    login_plain = user.password_plain
    user._credentials_created_this_call = credentials_created_this_call
    user._generated_login = login_name
    user._generated_password = login_plain

    user_name = f"{user.first_name or ''} {user.last_name or ''}".strip() or "Пользователь"
    login_url = getattr(settings, "WEB_APP_LOGIN_URL", None) or None

    logger.info(
        "Одобрение user_id=%s: is_tg_app=%s, email=%s, login_set=%s, password_plain_set=%s",
        user.id,
        is_tg_app,
        "да" if user.email else "нет",
        bool(login_name),
        bool(login_plain),
    )

    if is_tg_app and login_name and login_plain:
        try:
            tg_text = (
                "✅ Ваша заявка на регистрацию одобрена.\n\n"
                "Данные для входа на сайт:\n"
                f"Логин: {login_name}\n"
                f"Пароль: {login_plain}\n\n"
                "Сохраните пароль и смените его после первого входа."
            )
            if login_url:
                tg_text += f"\n\nСтраница входа: {login_url}"
            # Без HTML-разметки: пароль может содержать <>& и ломать parse_mode=HTML.
            await send_telegram_message(
                user.telegram_id,
                tg_text,
                parse_mode=None,
            )
        except Exception as e:
            logger.error(
                "Ошибка отправки в Telegram после одобрения user_id=%s: %s",
                user.id,
                e,
            )

    if user.email and login_name and login_plain:
        try:
            from email_service import send_credentials_to_user

            ok = await send_credentials_to_user(
                user_email=user.email.strip(),
                user_name=user_name,
                login=login_name,
                password=login_plain,
                login_url=login_url,
            )
            if ok:
                logger.info(
                    "Письмо с учётными данными отправлено user_id=%s на %s",
                    user.id,
                    user.email,
                )
            else:
                logger.warning(
                    "SMTP не подтвердил отправку учётных данных user_id=%s на %s",
                    user.id,
                    user.email,
                )
        except Exception as e:
            logger.error(
                "Исключение при отправке учётных данных на почту user_id=%s: %s",
                user.id,
                e,
            )
    elif login_name and login_plain:
        logger.warning(
            "После одобрения user_id=%s нет email в профиле — письмо с логином/паролем не отправлялось",
            user.id,
        )
    elif user.email:
        logger.error(
            "После одобрения user_id=%s нет login или password_plain в БД — письмо не отправлено",
            user.id,
        )

    return user

# --- ИЗМЕНЕНИЕ: Новая, простая формула расчета цены ---
def calculate_spasibki_price(price_rub: int) -> int:
    """Рассчитывает стоимость в 'спасибках' по курсу 50 рублей за 1 спасибку."""
    if price_rub <= 0:
        return 0
    return round(price_rub / 30)

def calculate_accumulation_forecast(price_spasibki: int) -> str:
    """Рассчитывает примерный прогноз накопления."""
    # Это очень упрощенная модель, основанная на ваших примерах.
    # Предполагаем, что средний пользователь получает около 1000 спасибок в месяц.
    months_needed = price_spasibki / 50
    
    if months_needed <= 1:
        return "около 1 месяца"
    elif months_needed <= 18: # до 1.5 лет
        return f"около {round(months_needed)} мес."
    else:
        years = round(months_needed / 12, 1)
        return f"около {years} лет"

async def _invalidate_market_cache(reason: str):
    try:
        await redis_cache.clear_all_users_key("market")
    except Exception as e:
        logger.warning(f"Не удалось очистить пользовательский кеш market ({reason}): {e}")
    # Серверный публичный кеш списка товаров — общий для всех пользователей.
    try:
        await redis_cache.delete_public("market:items")
    except Exception as e:
        logger.warning(f"Не удалось очистить публичный кеш market:items ({reason}): {e}")


async def _invalidate_feed_and_leaderboard(reason: str):
    """Инвалидирует кеш ленты и рейтинга для всех пользователей."""
    for key in ("feed", "leaderboard"):
        try:
            await redis_cache.clear_all_users_key(key)
        except Exception as e:
            logger.warning("Не удалось очистить кеш %s (%s): %s", key, reason, e)

# Мы переименуем старую функцию create_market_item
async def admin_create_market_item(db: AsyncSession, item: schemas.MarketItemCreate):
    from market_favorites_service import normalize_market_item_description
    from market_item_order_service import next_market_item_sort_order
    from object_storage import slugify_prize_folder

    calculated_price = item.price_rub // 30
    
    codes = []
    if item.is_auto_issuance and item.item_codes: # Проверяем правильное поле из схемы
        codes = [code.strip() for code in item.item_codes if code.strip()]
        stock = len(codes)
    else:
        stock = item.stock

    try:
        normalized_description = normalize_market_item_description(item.description)
    except ValueError as exc:
        raise ValueError(str(exc)) from exc

    db_item = models.MarketItem(
        name=item.name,
        description=normalized_description,
        price=calculated_price, 
        price_rub=item.price_rub,
        stock=stock,
        image_url=item.image_url,
        original_price=item.original_price,
        is_auto_issuance=item.is_auto_issuance,
        is_shared_gift=item.is_shared_gift,
        is_local_purchase=item.is_local_purchase,
        sort_order=await next_market_item_sort_order(db),
        prize_folder_slug=slugify_prize_folder(item.name) if item.is_auto_issuance and codes else None,
    )
    
    # Сначала добавляем основной товар в сессию, чтобы он получил ID
    db.add(db_item)
    await db.flush() # Это важно, чтобы db_item.id стал доступен

    # Теперь создаем коды, связанные с этим ID
    if codes:
        for code_value in codes:
            # Используем db_item.id напрямую
            db_code = models.ItemCode(code_value=code_value, market_item_id=db_item.id)
            db.add(db_code)

    await db.commit()
    await _invalidate_market_cache("создание товара")

    # --- ФИНАЛЬНОЕ ИСПРАВЛЕНИЕ ---
    # После сохранения, заново запрашиваем товар из базы,
    # но на этот раз сразу же подгружаем все связанные с ним коды.
    result = await db.execute(
        select(models.MarketItem)
        .where(models.MarketItem.id == db_item.id)
        .options(selectinload(models.MarketItem.codes))
    )
    created_item_with_codes = result.scalar_one_or_none()

    if created_item_with_codes is not None:
        try:
            import market_notification_service

            if market_notification_service.should_notify_market_discount(
                None,
                created_item_with_codes,
            ):
                market_notification_service.schedule_market_discount_notify(
                    created_item_with_codes.id,
                )
        except Exception as exc:
            logger.warning(
                "Не удалось поставить уведомление о скидке (create item %s): %s",
                db_item.id,
                exc,
            )

    # Возвращаем полностью загруженный объект
    return created_item_with_codes

async def admin_update_market_item(db: AsyncSession, item_id: int, item_data: schemas.MarketItemUpdate):
    print(f"--- [UPDATE ITEM {item_id}] Начало обновления ---") # <-- Лог 1
    print(f"Полученные данные item_data: {item_data.model_dump(exclude_unset=True)}") # <-- Лог 2

    db_item = await db.get(models.MarketItem, item_id)
    if not db_item:
        print(f"--- [UPDATE ITEM {item_id}] ОШИБКА: Товар не найден ---") # <-- Lог ошибки
        return None

    old_name = db_item.name

    item_before_update = SimpleNamespace(
        price=db_item.price,
        original_price=db_item.original_price,
    )

    print(f"Текущие данные товара ДО обновления: name='{db_item.name}', price={db_item.price}, stock={db_item.stock}, price_rub={db_item.price_rub}, original_price={db_item.original_price}") # <-- Лог 3 (Добавил больше полей)

    # Обновляем основные данные товара
    update_data = item_data.model_dump(exclude_unset=True)
    if "description" in update_data:
        from market_favorites_service import normalize_market_item_description

        try:
            update_data["description"] = normalize_market_item_description(
                update_data.get("description"),
            )
        except ValueError as exc:
            raise ValueError(str(exc)) from exc

    updated_fields_count = 0 # Счетчик реальных изменений
    for key, value in update_data.items():
        # Исключаем поля, которые обрабатываются отдельно
        if key not in ["added_stock", "new_item_codes"]:
            if key == "price_rub":
                # Цена в спасибках пересчитывается на сервере
                if value is not None and db_item.price_rub != value:
                    print(f"--- [UPDATE ITEM {item_id}] Обновляем поле 'price_rub': '{db_item.price_rub}' -> '{value}' ---") # <-- Лог 3.1
                    db_item.price_rub = value
                    updated_fields_count += 1

                recalculated_price = calculate_spasibki_price(value or 0)
                if db_item.price != recalculated_price:
                    print(f"--- [UPDATE ITEM {item_id}] Обновляем поле 'price': '{db_item.price}' -> '{recalculated_price}' ---") # <-- Лог 3.2
                    db_item.price = recalculated_price
                    updated_fields_count += 1
                continue

            # Проверяем, существует ли поле в модели и изменилось ли значение
            if hasattr(db_item, key) and getattr(db_item, key) != value:
                 print(f"--- [UPDATE ITEM {item_id}] Обновляем поле '{key}': '{getattr(db_item, key)}' -> '{value}' ---") # <-- Лог 3.1
                 setattr(db_item, key, value)
                 updated_fields_count += 1

    if (
        db_item.is_auto_issuance
        and "name" in update_data
        and isinstance(update_data.get("name"), str)
        and update_data["name"].strip()
        and update_data["name"].strip() != old_name
    ):
        from market_prize_asset_service import sync_prize_folder_after_rename

        await sync_prize_folder_after_rename(
            db,
            db_item,
            update_data["name"].strip(),
            previous_name=old_name,
        )
        updated_fields_count += 1

    # Логика для обычных товаров
    stock_changed = False
    if not db_item.is_auto_issuance and item_data.added_stock is not None and item_data.added_stock > 0:
        print(f"--- [UPDATE ITEM {item_id}] Добавляем к стоку обычного товара: {item_data.added_stock} ---") # <-- Лог 4a
        db_item.stock += item_data.added_stock
        stock_changed = True
        updated_fields_count += 1


    # Логика для автовыдачи
    new_codes_added = False
    added_code_values = [] # Список для лога
    if db_item.is_auto_issuance and item_data.new_item_codes:
        print(f"--- [UPDATE ITEM {item_id}] Получены новые коды для добавления: {len(item_data.new_item_codes)} шт. ---") # <-- Лог 4b
        for code_value in item_data.new_item_codes:
            stripped_code = code_value.strip()
            if stripped_code:
                new_code = models.ItemCode(code_value=stripped_code, market_item_id=db_item.id)
                db.add(new_code)
                added_code_values.append(stripped_code) # Собираем для лога
                new_codes_added = True

        if new_codes_added:
            print(f"--- [UPDATE ITEM {item_id}] Подготовлены к добавлению коды: {added_code_values} ---") # <-- Лог 4c
            await db.flush() # Сохраняем коды, чтобы обновить сток
            # Пересчитываем сток на основе ВСЕХ кодов (не только невыданных)
            current_codes_count = await db.scalar(select(func.count(models.ItemCode.id)).where(models.ItemCode.market_item_id == db_item.id))
            print(f"--- [UPDATE ITEM {item_id}] Новое общее кол-во кодов (сток): {current_codes_count} ---") # <-- Лог 4d
            if db_item.stock != current_codes_count:
                 db_item.stock = current_codes_count
                 stock_changed = True # Фиксируем, что сток изменился
                 updated_fields_count += 1


    # Проверяем, были ли вообще изменения
    if updated_fields_count == 0:
         print(f"--- [UPDATE ITEM {item_id}] Не обнаружено изменений для сохранения. Пропускаем commit. ---") # <-- Лог 5
         # Важно: все равно перечитываем, чтобы вернуть актуальные данные с кодами
         result = await db.execute(
             select(models.MarketItem)
             .where(models.MarketItem.id == item_id)
             .options(selectinload(models.MarketItem.codes))
         )
         return result.scalar_one_or_none()

    # Если изменения были, сохраняем
    try:
        print(f"--- [UPDATE ITEM {item_id}] Пытаемся сохранить {updated_fields_count} изменений... ---") # <-- Лог 6
        await db.commit()
        await _invalidate_market_cache(f"обновление товара {item_id}")
        print(f"--- [UPDATE ITEM {item_id}] Commit успешно выполнен ---") # <-- Лог 7
    except Exception as e:
        print(f"--- [UPDATE ITEM {item_id}] ОШИБКА во время commit: {type(e).__name__} - {e} ---") # <-- Лог Ошибки Commit
        await db.rollback()
        raise # Пробрасываем ошибку дальше, чтобы роутер ее поймал

    # Перечитываем объект из базы с кодами для корректного ответа
    # Используем новую сессию для чтения, чтобы не блокировать транзакцию
    print(f"--- [UPDATE ITEM {item_id}] Перечитываем товар из БД с кодами... ---") # <-- Лог 8
    result = await db.execute(
        select(models.MarketItem)
        .where(models.MarketItem.id == item_id)
        .options(selectinload(models.MarketItem.codes))
    )
    updated_item_with_codes = result.scalar_one_or_none()

    if updated_item_with_codes:
         print(f"Данные товара ПОСЛЕ обновления и перечитки: name='{updated_item_with_codes.name}', price={updated_item_with_codes.price}, stock={updated_item_with_codes.stock}, price_rub={updated_item_with_codes.price_rub}, original_price={updated_item_with_codes.original_price}") # <-- Лог 9
         try:
             import market_notification_service

             if market_notification_service.should_notify_market_discount(
                 item_before_update,
                 updated_item_with_codes,
             ):
                 market_notification_service.schedule_market_discount_notify(
                     updated_item_with_codes.id,
                 )
         except Exception as exc:
             logger.warning(
                 "Не удалось поставить уведомление о скидке (update item %s): %s",
                 item_id,
                 exc,
             )
    else:
         print(f"--- [UPDATE ITEM {item_id}] ОШИБКА: Не удалось перечитать товар после обновления ---") # <-- Лог ошибки перечитки

    return updated_item_with_codes


async def admin_delete_item_codes(
    db: AsyncSession,
    item_id: int,
    code_ids: list[int],
) -> models.MarketItem:
    """
    Удаляет невыданные коды/сертификаты товара.

    Уже выданные коды нельзя снять. Для призовых картинок пытается
    удалить объект из S3 (если файл уже удалён вручную — ок).
    """
    from object_storage import (
        delete_object_key,
        is_prize_asset_url,
        public_url_to_object_key,
    )

    unique_ids = sorted({int(code_id) for code_id in code_ids if code_id is not None})
    if not unique_ids:
        raise ValueError("Не указаны коды для удаления")

    item = await db.get(models.MarketItem, item_id)
    if not item or item.is_archived:
        raise ValueError("Товар не найден")

    result = await db.execute(
        select(models.ItemCode).where(
            models.ItemCode.market_item_id == item_id,
            models.ItemCode.id.in_(unique_ids),
        )
    )
    codes = list(result.scalars().all())
    if not codes:
        raise ValueError("Указанные коды не найдены у этого товара")

    issued = [code.id for code in codes if code.is_issued]
    if issued:
        raise ValueError(
            "Нельзя удалить уже выданные сертификаты: "
            + ", ".join(str(code_id) for code_id in issued)
        )

    for code in codes:
        if is_prize_asset_url(code.code_value):
            key = public_url_to_object_key(code.code_value)
            if key:
                await asyncio.to_thread(delete_object_key, key)
        await db.delete(code)

    await db.flush()
    available_count = await db.scalar(
        select(func.count(models.ItemCode.id)).where(
            models.ItemCode.market_item_id == item_id,
            models.ItemCode.is_issued.is_(False),
        )
    )
    item.stock = int(available_count or 0)
    await db.commit()
    await _invalidate_market_cache(f"удаление кодов товара {item_id}")

    refreshed = await db.execute(
        select(models.MarketItem)
        .where(models.MarketItem.id == item_id)
        .options(selectinload(models.MarketItem.codes))
    )
    updated = refreshed.scalar_one()
    updated.stock = item.stock
    return updated


async def archive_market_item(db: AsyncSession, item_id: int, restore: bool = False):
    """Архивирует или восстанавливает товар."""
    db_item = await db.get(models.MarketItem, item_id)
    if db_item:
        db_item.is_archived = not restore
        db_item.archived_at = datetime.utcnow() if not restore else None
        await db.commit()
        await _invalidate_market_cache(f"архивация товара {item_id}")
        return True
    return False

async def get_archived_items(db: AsyncSession):
    """Получает список архивированных товаров."""
    result = await db.execute(
        select(models.MarketItem)
        .options(selectinload(models.MarketItem.codes))
        .where(models.MarketItem.is_archived == True)
    )
    return result.scalars().all()

# --- Функция полного удаления товара ---
async def admin_delete_item_permanently(db: AsyncSession, item_id: int):
    # --- НАЧАЛО ИЗМЕНЕНИЙ: Безопасное удаление ---

    # 1. Проверяем, есть ли у товара связанные покупки
    purchases_count = await db.scalar(
        select(func.count(models.Purchase.id)).where(models.Purchase.item_id == item_id)
    )

    # 2. Если есть хотя бы одна покупка, вызываем ошибку
    if purchases_count > 0:
        raise ValueError("Невозможно удалить товар, так как он связан с историей покупок.")

    # 3. Если покупок нет, находим и удаляем товар
    db_item = await db.get(models.MarketItem, item_id)
    if not db_item:
        return False  # Товар не найден

    await db.delete(db_item)
    await db.commit()
    await _invalidate_market_cache(f"удаление товара {item_id}")
    return True # Успешное удаление
    
# --- ФУНКЦИИ ДЛЯ РУЛЕТКИ ---

async def assemble_tickets(db: AsyncSession, user_id: int):
    """Собирает части билетиков в целые билеты (4 к 1)."""
    user = await db.get(models.User, user_id)
    if not user or user.ticket_parts < 4:
        raise ValueError("Недостаточно частей для сборки билета.")
    
    new_tickets = user.ticket_parts // 4
    user.tickets += new_tickets
    user.ticket_parts %= 4 # Оставляем остаток (0, 1, 2 или 3)
    
    await db.commit()
    await db.refresh(user)
    return user

async def spin_roulette(db: AsyncSession, user_id: int):
    """
    Прокручивает рулетку, рассчитывает и начисляет выигрыш
    на основе взвешенного шанса для чисел от 1 до 15.
    """
    user = await db.get(models.User, user_id)
    if not user or user.tickets < 1:
        raise ValueError("Недостаточно билетов для прокрутки.")

    user.tickets -= 1

    # --- НОВАЯ ЛОГИКА ВЗВЕШЕННОГО ШАНСА ---

    # Определяем призы и их шансы
    # Формат: (приз, шанс_в_процентах)
    prize_tiers = {
        'small': (list(range(1, 5)), 65),    # Призы от 1 до 5, шанс 65%
        'medium': (list(range(6, 10)), 30),   # Призы от 6 до 10, шанс 30%
        'large': (list(range(11, 15)), 5)     # Призы от 11 до 15, шанс 5%
    }
    
    # Выбираем тир на основе шансов
    tiers = [tier for tier in prize_tiers.keys()]
    weights = [prize_tiers[tier][1] for tier in tiers]
    chosen_tier = random.choices(tiers, weights=weights, k=1)[0]
    
    # Выбираем случайный приз из выпавшего тира
    possible_prizes = prize_tiers[chosen_tier][0]
    prize = random.choice(possible_prizes)

    user.balance += prize

    # Записываем выигрыш в историю
    win_record = models.RouletteWin(user_id=user_id, amount=prize)
    db.add(win_record)
    
    await db.commit()
    await db.refresh(user)
    return {"prize_won": prize, "new_balance": user.balance, "new_tickets": user.tickets}

ROULETTE_PUBLIC_FEED_MIN_AMOUNT = 5


async def get_roulette_history(
    db: AsyncSession,
    *,
    offset: int = 0,
    limit: int = 20,
) -> tuple[list[models.RouletteWin], bool]:
    """Получает страницу истории выигрышей для публичной ленты (только > 5 спасибок)."""
    safe_limit = min(max(limit, 1), 50)
    safe_offset = max(offset, 0)
    result = await db.execute(
        select(models.RouletteWin)
        .options(selectinload(models.RouletteWin.user))
        .where(models.RouletteWin.amount > ROULETTE_PUBLIC_FEED_MIN_AMOUNT)
        .order_by(models.RouletteWin.timestamp.desc())
        .offset(safe_offset)
        .limit(safe_limit + 1)
    )
    rows = list(result.scalars().all())
    has_more = len(rows) > safe_limit
    return rows[:safe_limit], has_more

# --- НОВЫЕ ФУНКЦИИ ДЛЯ ПЛАНИРОВЩИКА (CRON) ---

async def reset_ticket_parts(db: AsyncSession):
    """Сбрасывает части билетиков у пользователей, если прошло 3 месяца."""
    three_months_ago = date.today() - relativedelta(months=3)
    await db.execute(
        update(models.User)
        .where(models.User.last_ticket_part_reset <= three_months_ago)
        .values(ticket_parts=0, last_ticket_part_reset=date.today())
    )
    await db.commit()

async def reset_tickets(db: AsyncSession):
    """Сбрасывает билетики у пользователей, если прошло 4 месяца."""
    four_months_ago = date.today() - relativedelta(months=4)
    await db.execute(
        update(models.User)
        .where(models.User.last_ticket_reset <= four_months_ago)
        .values(tickets=0, last_ticket_reset=date.today())
    )
    await db.commit()

async def reset_daily_transfer_limits(db: AsyncSession):
    """Сбрасывает счетчик ежедневных переводов для всех пользователей."""
    await db.execute(
        update(models.User).values(daily_transfer_count=0, daily_transfer_count_for_date=None)
    )
    await db.commit()

# --- ДОБАВЬТЕ ЭТИ НОВЫЕ ФУНКЦИИ В КОНЕЦ ФАЙЛА ---

async def process_pkpass_file(db: AsyncSession, user_id: int, file_content: bytes):
    """
    Обрабатывает файл .pkpass, извлекает данные и СИНХРОНИЗИРУЕТ
    имя и фамилию пользователя с данными карты.
    """
    user = await db.get(models.User, user_id)
    if not user:
        print(f"User not found for user_id: {user_id}")
        return None

    try:
        print(f"Starting pkpass file processing for user {user_id}, file size: {len(file_content)} bytes")
        
        # Проверяем, что файл не пустой
        if not file_content or len(file_content) == 0:
            raise ValueError("File content is empty")
        
        # Пытаемся открыть как ZIP архив
        try:
            pass_zip = zipfile.ZipFile(io.BytesIO(file_content), 'r')
        except zipfile.BadZipFile as e:
            print(f"Invalid ZIP file format: {e}")
            raise ValueError(f"Файл не является корректным .pkpass файлом (неверный формат ZIP): {e}")
        
        with pass_zip:
            # Проверяем наличие pass.json
            if 'pass.json' not in pass_zip.namelist():
                available_files = ', '.join(pass_zip.namelist())
                print(f"pass.json not found in archive. Available files: {available_files}")
                raise ValueError(f"Файл pass.json не найден в архиве. Найдены файлы: {available_files}")
            
            pass_json_bytes = pass_zip.read('pass.json')
            print(f"pass.json read successfully, size: {len(pass_json_bytes)} bytes")
            
            try:
                pass_data = json.loads(pass_json_bytes)
            except json.JSONDecodeError as e:
                print(f"Invalid JSON in pass.json: {e}")
                raise ValueError(f"Ошибка парсинга JSON в pass.json: {e}")
            
            print(f"pass.json parsed successfully. Keys: {list(pass_data.keys())}")
            
            # --- 1. Извлекаем все нужные данные ---
            
            # Штрих-код (как и раньше)
            barcode_data = pass_data.get('barcode', {}).get('message')
            if not barcode_data:
                print("Barcode data not found in pass.json")
                print(f"Barcode structure: {pass_data.get('barcode')}")
                raise ValueError("Данные штрих-кода не найдены в pass.json")

            print(f"Barcode extracted: {barcode_data}")

            # Баланс (как и раньше)
            card_balance = "0"
            header_fields = pass_data.get('storeCard', {}).get('headerFields', [])
            print(f"Header fields: {header_fields}")
            for field in header_fields:
                if field.get('key') == 'field0': # Судя по файлу, ключ баланса 'field0'
                    card_balance = str(field.get('value'))
                    print(f"Balance found: {card_balance}")
                    break
            
            # --- 2. НАЧАЛО НОВОЙ ЛОГИКИ: Извлекаем Имя и Фамилию ---
            full_name_from_card = None
            auxiliary_fields = pass_data.get('storeCard', {}).get('auxiliaryFields', [])
            print(f"Auxiliary fields: {auxiliary_fields}")
            for field in auxiliary_fields:
                # Ищем поле, где label "Владелец карты"
                if field.get('label') == 'Владелец карты':
                    full_name_from_card = field.get('value')
                    print(f"Card owner found: {full_name_from_card}")
                    break

            # --- 3. Обновляем профиль пользователя, если имя найдено ---
            if full_name_from_card:
                # Делим "Виктория Никулина" на ["Виктория", "Никулина"]
                name_parts = full_name_from_card.split()
                first_name_from_card = name_parts[0] if len(name_parts) > 0 else ""
                last_name_from_card = " ".join(name_parts[1:]) if len(name_parts) > 1 else ""

                # Сравниваем и обновляем, если есть расхождения
                if user.first_name != first_name_from_card and first_name_from_card:
                    print(f"Updating first_name: {user.first_name} -> {first_name_from_card}")
                    user.first_name = first_name_from_card
                if user.last_name != last_name_from_card and last_name_from_card:
                    print(f"Updating last_name: {user.last_name} -> {last_name_from_card}")
                    user.last_name = last_name_from_card
            
            # --- 4. Сохраняем данные карты в профиль ---
            user.card_barcode = barcode_data
            user.card_balance = card_balance
            
            await db.commit()
            await db.refresh(user)
            print(f"Pkpass file processed successfully for user {user_id}")
            return user
            
    except ValueError as e:
        # ValueError - это ожидаемые ошибки валидации, логируем и пробрасываем дальше
        print(f"Validation error processing pkpass file for user {user_id}: {e}")
        raise
    except Exception as e:
        # Неожиданные ошибки
        print(f"Unexpected error processing pkpass file for user {user_id}: {e}")
        print(traceback.format_exc())
        raise ValueError(f"Ошибка при обработке файла: {str(e)}")

async def delete_user_card(db: AsyncSession, user_id: int):
    user = await db.get(models.User, user_id)
    if user:
        user.card_barcode = None
        user.card_balance = None # --- ИЗМЕНЕНИЕ: Также очищаем баланс ---
        await db.commit()
        await db.refresh(user)
    return user

# ... (в самом конце файла, после delete_user_card)

# --- НАЧАЛО: НОВЫЕ ФУНКЦИИ ДЛЯ СОГЛАСОВАНИЯ ПРОФИЛЯ ---

async def request_profile_update(db: AsyncSession, user: models.User, update_data: schemas.ProfileUpdateRequest):
    """
    Создает запрос на обновление профиля и отправляет уведомление админам.
    """
    
    # 1. Собираем старые данные для сравнения
    old_data = {
        "last_name": user.last_name,
        "department": user.department,
        "position": user.position,
        "phone_number": user.phone_number,
        "date_of_birth": user.date_of_birth.isoformat() if user.date_of_birth else None,
        "email": user.email,
    }
    
    # 2. Собираем запрошенные новые данные
    new_data_raw = update_data.model_dump()
    new_data_raw.pop("date_of_birth", None)
    
    # 3. Сравниваем, чтобы найти только РЕАЛЬНЫЕ изменения
    actual_new_data = {}
    has_changes = False
    for key, new_val in new_data_raw.items():
        old_val = old_data.get(key)
        if str(old_val or "") != str(new_val or ""): # Сравниваем как строки
             actual_new_data[key] = new_val
             has_changes = True

    if not has_changes:
        # Пользователь нажал "Сохранить", ничего не изменив
        raise ValueError("Изменений не найдено.")

    # 4. Создаем запись в таблице PendingUpdate
    db_update_request = models.PendingUpdate(
        user_id=user.id,
        old_data=old_data, # Сохраняем все старые данные
        new_data=actual_new_data # Сохраняем только то, что изменилось
    )
    db.add(db_update_request)
    await db.commit()
    await db.refresh(db_update_request)

    # 5. Формируем красивое сообщение для админа (сравнение)
    message_lines = [
        f"👤 <b>Запрос на смену данных от:</b> @{escape_html(user.username or user.first_name or '')} ({escape_html(user.last_name or '')})\n"
    ]
    
    for key, new_val in actual_new_data.items():
        old_val = old_data.get(key)
        field_name = key.replace('_', ' ').capitalize()
        old_val_str = escape_html(str(old_val)) if old_val else 'не указано'
        new_val_str = escape_html(str(new_val)) if new_val else 'не указано'
        message_lines.append(f"<b>{escape_html(field_name)}</b>:\n  ↳ Старое: <code>{old_val_str}</code>\n  ↳ Новое: <code>{new_val_str}</code>\n")

    # 6. Отправляем сообщение админу
    admin_message_text = "\n".join(message_lines)
    
    keyboard = {
        "inline_keyboard": [
            [
                {"text": "✅ Одобрить", "callback_data": f"approve_update_{db_update_request.id}"},
                {"text": "❌ Отклонить", "callback_data": f"reject_update_{db_update_request.id}"}
            ]
        ]
    }

    notify_result = await safe_admin_notify(
        chat_id=settings.TELEGRAM_CHAT_ID,
        text=admin_message_text,
        reply_markup=keyboard,
        message_thread_id=settings.TELEGRAM_UPDATE_TOPIC_ID,
    )
    if not notify_result.get("ok"):
        logger.error(
            "Не удалось доставить запрос на изменение профиля в админ-чат: %s",
            notify_result.get("error"),
        )

    return db_update_request


async def process_profile_update(db: AsyncSession, update_id: int, action: str):
    """
    Обрабатывает решение админа (Одобрить/Отклонить) по запросу на обновление.
    Возвращает (user, status)
    """
    # 1. Находим сам запрос на обновление
    result = await db.execute(select(models.PendingUpdate).where(models.PendingUpdate.id == update_id))
    pending_update = result.scalars().first()
    
    if not pending_update or pending_update.status != 'pending':
        # Этот запрос уже обработан
        return None, None 

    user = await get_user(db, pending_update.user_id)
    if not user:
        await db.delete(pending_update) # Пользователя нет, удаляем "мусорный" запрос
        await db.commit()
        return None, None

    if action == "approve":
        # 3. ОДОБРЕНО: Применяем изменения (которые хранятся в new_data) к пользователю
        for key, value in pending_update.new_data.items():
            if key == "date_of_birth":
                continue
            setattr(user, key, value)

        pending_update.status = "approved"
        await db.delete(pending_update) # Удаляем запрос после выполнения
        await db.commit() # Сохраняем и пользователя, и удаление запроса
        
        return user, "approved"
        
    elif action == "reject":
        # 4. ОТКЛОНЕНО: Просто удаляем запрос
        pending_update.status = "rejected"
        await db.delete(pending_update)
        await db.commit()
        
        return user, "rejected"

    return None, None

# --- НОВАЯ ФУНКЦИЯ ДЛЯ ПОИСКА ПОЛЬЗОВАТЕЛЕЙ ---
async def search_users_by_name(db: AsyncSession, query: str):
    """
    Ищет пользователей по частичному совпадению в имени, фамилии, username или номере телефона.
    Поиск регистронезависимый.
    """
    if not query:
        return []
    
    # Убираем символ @ из начала запроса, если он есть (для поиска по username)
    clean_query = query.lstrip('@')
    
    # Создаем шаблон для поиска "внутри" строки (например, "ан" найдет "Иван")
    search_query = f"%{clean_query}%"
    
    result = await db.execute(
        select(models.User).filter(
            and_(
                or_(
                    models.User.first_name.ilike(search_query),
                    models.User.last_name.ilike(search_query),
                    models.User.username.ilike(search_query),
                    models.User.phone_number.ilike(search_query)
                ),
                models.User.status != 'deleted',  # Исключаем анонимизированных пользователей
                models.User.status != 'rejected'  # Исключаем отклоненных пользователей
            )
        ).limit(20) # Ограничиваем вывод, чтобы не возвращать тысячи пользователей
    )
    return result.scalars().all()

# --- НАЧАЛО: НОВЫЕ ФУНКЦИИ ДЛЯ АДМИН-ПАНЕЛИ УПРАВЛЕНИЯ ПОЛЬЗОВАТЕЛЯМИ ---

async def get_all_users_for_admin(db: AsyncSession):
    """Получает всех пользователей для админ-панели."""
    result = await db.execute(
        select(models.User)
        .where(models.User.status != 'deleted')
        .order_by(models.User.last_name)
    )
    return result.scalars().all()

async def admin_update_user(db: AsyncSession, user_id: int, user_data: schemas.AdminUserUpdate, admin_user: models.User):
    """
    Обновляет данные пользователя от имени администратора и отправляет лог.
    (Версия с исправленной логикой сравнения)
    """
    from admin_utils import user_can_grant_admin

    user = await get_user(db, user_id)
    if not user:
        return None
    
    update_data = user_data.model_dump(exclude_unset=True)
    teams_bonus_card_update = update_data.pop("teams_bonus_card", None)
    if "is_admin" in update_data and not user_can_grant_admin(admin_user):
        raise PermissionError(
            "Назначать администраторов могут только админы из TELEGRAM_ADMIN_IDS"
        )
    changes_log = []
    login_changed = False
    password_changed = False

    # Проходим по всем полям, которые пришли с фронтенда
    for key, new_value in update_data.items():
        old_value = getattr(user, key, None)
        
        # Нормализуем значение login: пустая строка = None
        if key == 'login':
            # Для сравнения нормализуем значения (пустая строка = None)
            normalized_old = None if (old_value is None or old_value == '') else old_value
            normalized_new = None if (new_value is None or new_value == '') else new_value
            # Используем нормализованные значения для сравнения
            old_value_for_compare = normalized_old
            new_value_for_compare = normalized_new
        else:
            old_value_for_compare = old_value
            new_value_for_compare = new_value
        
        # --- НАЧАЛО НОВОЙ, УМНОЙ ЛОГИКИ СРАВНЕНИЯ ---
        is_changed = False
        
        # 1. Отдельно обрабатываем дату, т.к. сравниваем объект date и строку
        if isinstance(old_value_for_compare, date):
            old_value_str = old_value_for_compare.isoformat()
            if old_value_str != new_value_for_compare:
                is_changed = True
        # 2. Отдельно обрабатываем None и пустые строки для текстовых полей
        elif (old_value_for_compare is None and new_value_for_compare != "") or \
             (new_value_for_compare is None and old_value_for_compare != ""):
            # Считаем изменением, если было "ничего", а стала пустая строка (и наоборот)
            # Это можно закомментировать, если такое поведение не нужно
            if str(old_value_for_compare) != str(new_value_for_compare):
                 is_changed = True
        # 3. Сравниваем все остальные типы (числа, строки, булевы) напрямую
        elif type(old_value_for_compare) != type(new_value_for_compare) and old_value_for_compare is not None:
             # Если типы разные (например, int и str), пытаемся привести к типу из БД
             try:
                 if old_value_for_compare != type(old_value_for_compare)(new_value_for_compare):
                     is_changed = True
             except (ValueError, TypeError):
                 is_changed = True # Не смогли привести типы - точно изменение
        elif old_value_for_compare != new_value_for_compare:
            is_changed = True
        # --- КОНЕЦ НОВОЙ ЛОГИКИ СРАВНЕНИЯ ---

        if is_changed:
            changes_log.append(f"  - {key}: `{old_value}` -> `{new_value}`")
            if key == "login":
                login_changed = True
            elif key == "password" and new_value:
                password_changed = True

        # Применяем изменения к объекту пользователя (конвертируя дату)
        if key == 'date_of_birth' and new_value:
            try:
                setattr(user, key, date.fromisoformat(new_value))
            except (ValueError, TypeError):
                setattr(user, key, None)
        elif key == 'password' and new_value:
            # Хешируем пароль перед сохранением
            user.password_hash = get_password_hash(new_value)
            # Сохраняем пароль в открытом виде для админов
            user.password_plain = new_value
            # Не сохраняем сам пароль в поле password (его там нет в модели)
        elif key == 'login':
            # Специальная обработка для поля login:
            # 1. Преобразуем пустую строку в None (чтобы избежать нарушения уникального ограничения)
            # 2. Проверяем уникальность перед установкой
            if new_value is None or new_value == '':
                # Пустая строка или None - устанавливаем None
                user.login = None
            else:
                # Проверяем уникальность логина перед установкой
                result = await db.execute(
                    select(models.User).where(
                        models.User.login == new_value,
                        models.User.id != user_id
                    )
                )
                existing_user = result.scalar_one_or_none()
                if existing_user:
                    raise ValueError(f"Логин '{new_value}' уже занят другим пользователем")
                user.login = new_value
        elif key == 'email':
            user.email = None if (new_value is None or new_value == '') else new_value
        else:
            setattr(user, key, new_value)
    
    # Автоматически включаем browser_auth_enabled, если есть логин и пароль
    if user.login and user.password_hash:
        if not user.browser_auth_enabled:
            user.browser_auth_enabled = True
            changes_log.append(f"  - browser_auth_enabled: `False` -> `True` (автоматически включено при наличии логина и пароля)")
    
    if teams_bonus_card_update is not None:
        import teams_bonus_client

        if not teams_bonus_client.teams_bonus_configured():
            raise ValueError(
                "Интеграция Teams Bonus не настроена (TEAMS_BONUS_ENABLED, URL и ключ)"
            )
        try:
            link_result = await teams_bonus_client.link_teams_bonus_holder(
                user_id,
                teams_bonus_card_update,
                replace_conflicts=True,
            )
        except teams_bonus_client.TeamsBonusError as exc:
            raise ValueError(exc.message) from exc
        public_number = link_result.get("public_number") or ""
        if public_number:
            changes_log.append(
                f"  - teams_bonus_card: привязана `{public_number}` (ID Спасибо {user_id})"
            )
        else:
            changes_log.append("  - teams_bonus_card: привязка снята")

    # Отправляем уведомление, только если были реальные изменения
    if changes_log:
        await db.commit()
        await db.refresh(user)

        admin_name = f"@{admin_user.username}" if admin_user.username else f"{admin_user.first_name} {admin_user.last_name}"
        target_user_name = f"@{user.username}" if user.username else f"{user.first_name} {user.last_name}"
        
        log_message = (
            f"✏️ <b>Админ изменил профиль</b>\n\n"
            f"👤 <b>Администратор:</b> {escape_html(admin_name)}\n"
            f"🎯 <b>Пользователь:</b> {escape_html(target_user_name)}\n\n"
            f"<b>Изменения:</b>\n" + "\n".join([escape_html(change) for change in changes_log])
        )
        await safe_admin_notify(
            chat_id=settings.TELEGRAM_CHAT_ID,
            text=log_message,
            message_thread_id=settings.TELEGRAM_ADMIN_LOG_TOPIC_ID,
        )
        
        # Письмо с логином/паролем — только если их реально изменили, а не при смене email и т.п.
        if (login_changed or password_changed) and user.email and user.login and user.password_plain:
            try:
                from email_service import send_credentials_to_user
                login_url = getattr(settings, 'WEB_APP_LOGIN_URL', None)
                user_name = f"{user.first_name or ''} {user.last_name or ''}".strip() or "Пользователь"
                sent = await send_credentials_to_user(
                    user_email=user.email,
                    user_name=user_name,
                    login=user.login,
                    password=user.password_plain,
                    login_url=login_url
                )
                if sent:
                    logger.info(
                        "Email с учетными данными отправлен пользователю %s (ID: %s)",
                        user.email,
                        user.id,
                    )
                else:
                    logger.warning(
                        "Email с учетными данными не отправлен пользователю %s (ID: %s)",
                        user.email,
                        user.id,
                    )
            except Exception as e:
                logger.error(f"Ошибка при отправке учетных данных на email {user.email}: {e}")
                import traceback
                traceback.print_exc()
                # Не прерываем выполнение, если не удалось отправить email
    else:
        # Если изменений не было, ничего не сохраняем и не отправляем
        pass

    return user

# --- удаление пользователей ---
async def admin_delete_user(db: AsyncSession, user_id: int, admin_user: models.User):
    """Анонимизирует пользователя, удаляя его личные данные, но сохраняя историю."""
    user_to_anonymize = await db.get(models.User, user_id)
    if not user_to_anonymize:
        # Если пользователь не найден, возвращаем None, чтобы обработать это в роутере
        return None
    if user_to_anonymize.id == admin_user.id:
        raise ValueError("Администратор не может удалить сам себя.")

    # --- НАЧАЛО ИЗМЕНЕНИЙ: Анонимизация вместо удаления ---

    # 1. Сохраняем имена для лога, пока они еще не стерты
    admin_name = f"{admin_user.first_name} {admin_user.last_name or ''}".strip()
    target_user_name = f"{user_to_anonymize.first_name} {user_to_anonymize.last_name or ''}".strip()

    # 2. Находим минимальный отрицательный telegram_id для последовательной нумерации
    # Это позволяет избежать конфликтов уникальности в БД
    result = await db.execute(
        select(func.min(models.User.telegram_id))
        .where(models.User.telegram_id < 0)
    )
    min_negative_id = result.scalar()
    
    # Если есть уже анонимизированные пользователи, берем следующий номер
    # Если нет, начинаем с -1
    new_telegram_id = (min_negative_id - 1) if min_negative_id else -1

    # 3. Затираем личные данные пользователя
    user_to_anonymize.first_name = "Удаленный"
    user_to_anonymize.last_name = "Пользователь"
    user_to_anonymize.telegram_id = new_telegram_id  # Устанавливаем последовательный отрицательный ID
    user_to_anonymize.username = None       # <-- Требует изменений в базе данных, которые мы обсуждали
    user_to_anonymize.phone_number = ""  # Пустая строка вместо None (поле nullable=False)
    user_to_anonymize.position = "Удален"  # Анонимизируем должность (поле nullable=False)
    user_to_anonymize.department = "Удален"  # Анонимизируем отдел (поле nullable=False)
    user_to_anonymize.date_of_birth = date(1900, 1, 1)  # Дефолтная дата (поле nullable=False)
    user_to_anonymize.telegram_photo_url = None
    user_to_anonymize.is_admin = False
    user_to_anonymize.status = "deleted" # Меняем статус, чтобы скрыть его из списков

    # 4. Сохраняем изменения в базе
    db.add(user_to_anonymize)
    await db.commit()

    # 5. Отправляем уведомление об анонимизации
    log_message = (
        f"🗑️ <b>Админ анонимизировал пользователя</b>\n\n"
        f"👤 <b>Администратор:</b> {escape_html(admin_name)} (<code>{admin_user.id}</code>)\n"
        f"🎯 <b>Бывший пользователь:</b> {escape_html(target_user_name)} (<code>{user_id}</code>)\n\n"
        f"Личные данные пользователя стерты, история транзакций сохранена."
    )
    await safe_admin_notify(
        chat_id=config.settings.TELEGRAM_CHAT_ID,
        text=log_message,
        message_thread_id=config.settings.TELEGRAM_ADMIN_LOG_TOPIC_ID,
    )

    # 6. Возвращаем измененный (теперь анонимный) объект пользователя
    return user_to_anonymize

# --- ФУНКЦИИ ДЛЯ УПРАВЛЕНИЯ УЧЕТНЫМИ ДАННЫМИ ---
async def set_user_credentials(db: AsyncSession, user_id: int, login: str, password: str):
    """
    Устанавливает логин и пароль для пользователя.
    Включает browser_auth_enabled для возможности входа через браузер.
    """
    # Получаем пользователя
    user = await get_user(db, user_id)
    if not user:
        raise ValueError("Пользователь не найден")
    
    # Валидация логина
    if len(login) < 3:
        raise ValueError("Логин должен содержать минимум 3 символа")
    
    # Валидация пароля
    if len(password) < 6:
        raise ValueError("Пароль должен содержать минимум 6 символов")
    
    # Проверяем, не занят ли логин другим пользователем
    result = await db.execute(
        select(models.User).where(
            models.User.login == login,
            models.User.id != user_id
        )
    )
    existing_user = result.scalar_one_or_none()
    
    if existing_user:
        raise ValueError("Логин уже занят другим пользователем")
    
    # Устанавливаем логин и пароль
    user.login = login
    user.password_hash = get_password_hash(password)
    user.password_plain = password  # Сохраняем пароль в открытом виде для админов
    user.browser_auth_enabled = True
    
    await db.commit()
    await db.refresh(user)
    
    # Отправляем учетные данные пользователю в Telegram
    if user.telegram_id and user.telegram_id >= 0:
        message_text = (
            f"🔐 <b>Ваши учетные данные для входа в систему</b>\n\n"
            f"👤 <b>Логин:</b> <code>{escape_html(user.login)}</code>\n"
            f"🔑 <b>Пароль:</b> <code>{escape_html(password)}</code>\n\n"
            f"⚠️ <i>Сохраните эти данные в безопасном месте. Пароль больше не будет показан.</i>"
        )
        
        try:
            await send_telegram_message(
                chat_id=user.telegram_id,
                text=message_text,
                parse_mode='HTML'
            )
        except Exception as e:
            logger.error(f"Не удалось отправить учетные данные пользователю {user.id} ({user.telegram_id}) в Telegram: {e}")

    await _create_notification(
        db, user.id, "system",
        "Учётные данные для входа",
        f"Вам назначены учётные данные для входа через браузер. Логин: {user.login}",
    )
    await db.commit()

    return user

# --- ФУНКЦИЯ ДЛЯ ИЗМЕНЕНИЯ ПАРОЛЯ ПОЛЬЗОВАТЕЛЯ ---
async def admin_change_user_password(db: AsyncSession, user_id: int, new_password: str, admin_user: models.User):
    """
    Изменяет пароль пользователя от имени администратора.
    """
    user = await get_user(db, user_id)
    if not user:
        raise ValueError("Пользователь не найден")
    
    # Валидация пароля
    if len(new_password) < 6:
        raise ValueError("Пароль должен содержать минимум 6 символов")
    
    # Обновляем пароль
    user.password_hash = get_password_hash(new_password)
    user.password_plain = new_password  # Сохраняем пароль в открытом виде для админов
    
    # Если пароль установлен, включаем browser_auth_enabled
    if user.login:
        user.browser_auth_enabled = True
    
    await db.commit()
    await db.refresh(user)
    
    # Отправляем уведомление в Telegram
    admin_name = f"@{admin_user.username}" if admin_user.username else f"{admin_user.first_name} {admin_user.last_name}"
    target_user_name = f"@{user.username}" if user.username else f"{user.first_name} {user.last_name}"
    
    log_message = (
        f"🔑 <b>Админ изменил пароль пользователя</b>\n\n"
        f"👤 <b>Администратор:</b> {escape_html(admin_name)}\n"
        f"🎯 <b>Пользователь:</b> {escape_html(target_user_name)}\n"
        f"👤 <b>Логин:</b> <code>{escape_html(user.login or 'не установлен')}</code>"
    )
    
    notify_result = await safe_admin_notify(
        chat_id=settings.TELEGRAM_CHAT_ID,
        text=log_message,
        message_thread_id=settings.TELEGRAM_ADMIN_LOG_TOPIC_ID,
    )
    if not notify_result.get("ok"):
        logger.error(
            "Не удалось отправить уведомление об изменении пароля: %s",
            notify_result.get("error"),
        )

    return user

# --- ФУНКЦИЯ ДЛЯ УДАЛЕНИЯ ПАРОЛЯ ПОЛЬЗОВАТЕЛЯ ---
async def admin_delete_user_password(db: AsyncSession, user_id: int, admin_user: models.User):
    """
    Удаляет пароль пользователя, отключая вход через браузер.
    """
    user = await get_user(db, user_id)
    if not user:
        raise ValueError("Пользователь не найден")
    
    # Удаляем пароль и отключаем вход через браузер
    user.password_hash = None
    user.password_plain = None
    user.browser_auth_enabled = False
    
    await db.commit()
    await db.refresh(user)
    
    # Отправляем уведомление в Telegram
    admin_name = f"@{admin_user.username}" if admin_user.username else f"{admin_user.first_name} {admin_user.last_name}"
    target_user_name = f"@{user.username}" if user.username else f"{user.first_name} {user.last_name}"
    
    log_message = (
        f"🗑️ <b>Админ удалил пароль пользователя</b>\n\n"
        f"👤 <b>Администратор:</b> {escape_html(admin_name)}\n"
        f"🎯 <b>Пользователь:</b> {escape_html(target_user_name)}\n"
        f"⚠️ <b>Вход через браузер отключен</b>"
    )
    
    notify_result = await safe_admin_notify(
        chat_id=settings.TELEGRAM_CHAT_ID,
        text=log_message,
        message_thread_id=settings.TELEGRAM_ADMIN_LOG_TOPIC_ID,
    )
    if not notify_result.get("ok"):
        logger.error(
            "Не удалось отправить уведомление об удалении пароля: %s",
            notify_result.get("error"),
        )
    
    return user

# --- ФУНКЦИЯ ДЛЯ ПРОВЕРКИ ЛОГИНА И ПАРОЛЯ ---
async def verify_user_credentials(db: AsyncSession, login: str, password: str):
    """
    Проверяет логин и пароль пользователя.
    Поиск выполняется по полю login или email.
    Возвращает пользователя, если учетные данные верны, иначе None.
    """
    login_trimmed = login.strip()
    result = await db.execute(
        select(models.User).where(
            or_(
                models.User.login == login_trimmed,
                models.User.email == login_trimmed,
            ),
            models.User.browser_auth_enabled == True,
        )
    )
    user = result.scalar_one_or_none()
    
    if not user:
        return None
    
    # Проверяем пароль
    if not user.password_hash:
        return None
    
    if not verify_password(password, user.password_hash):
        return None
    
    # Обновляем время последнего входа
    user.last_login_date = datetime.utcnow()
    await db.commit()
    await db.refresh(user)
    
    return user


# --- ФУНКЦИЯ ДЛЯ ГЕНЕРАЦИИ ЛОГИНА НА ОСНОВЕ ИМЕНИ И ФАМИЛИИ ---
def generate_login_from_name(first_name: Optional[str], last_name: Optional[str], user_id: int) -> str:
    """
    Генерирует логин на основе имени и фамилии пользователя с транслитерацией.
    Транслитерирует русские символы в латиницу (например, "Роман Мазов" -> "roman.mazov").
    Если имя/фамилия отсутствуют, использует user_id.
    """
    import re
    
    # Транслитерация кириллицы в латиницу
    translit_map = {
        'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'yo',
        'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm',
        'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u',
        'ф': 'f', 'х': 'h', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'sch',
        'ъ': '', 'ы': 'y', 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya',
        # Заглавные буквы
        'А': 'a', 'Б': 'b', 'В': 'v', 'Г': 'g', 'Д': 'd', 'Е': 'e', 'Ё': 'yo',
        'Ж': 'zh', 'З': 'z', 'И': 'i', 'Й': 'y', 'К': 'k', 'Л': 'l', 'М': 'm',
        'Н': 'n', 'О': 'o', 'П': 'p', 'Р': 'r', 'С': 's', 'Т': 't', 'У': 'u',
        'Ф': 'f', 'Х': 'h', 'Ц': 'ts', 'Ч': 'ch', 'Ш': 'sh', 'Щ': 'sch',
        'Ъ': '', 'Ы': 'y', 'Ь': '', 'Э': 'e', 'Ю': 'yu', 'Я': 'ya'
    }
    
    def transliterate(text: str) -> str:
        """Транслитерирует текст с кириллицы на латиницу."""
        if not text:
            return ''
        result = ''
        for char in text:
            char_lower = char.lower()
            if char_lower in translit_map:
                result += translit_map[char_lower]
            elif char.isalnum():
                result += char_lower
        return result
    
    # Транслитерируем имя и фамилию
    first_translit = transliterate(first_name) if first_name else ''
    last_translit = transliterate(last_name) if last_name else ''
    
    # Формируем логин
    if first_translit and last_translit:
        base_login = f"{first_translit}.{last_translit}"
    elif first_translit:
        base_login = first_translit
    elif last_translit:
        base_login = last_translit
    else:
        base_login = f"user{user_id}"
    
    # Очищаем от всех недопустимых символов, оставляем только буквы, цифры и точку
    base_login = re.sub(r'[^a-z0-9.]', '', base_login.lower())
    
    # Если логин пустой или слишком короткий, используем user_id
    if not base_login or len(base_login) < 3:
        base_login = f"user{user_id}"
    
    return base_login

# --- ФУНКЦИЯ ДЛЯ ГЕНЕРАЦИИ СЛУЧАЙНОГО ПАРОЛЯ ---
def generate_random_password(length: int = 12) -> str:
    """Генерирует случайный пароль заданной длины."""
    import secrets
    import string
    
    charset = string.ascii_letters + string.digits + '!@#$%^&*'
    password = ''.join(secrets.choice(charset) for _ in range(length))
    return password

async def bulk_send_credentials(
    db: AsyncSession,
    custom_message: str = "",
    include_active: bool = True,
    include_blocked: bool = True,
    regenerate_existing: bool = False
):
    """
    Генерирует логины и пароли для пользователей и отправляет их через Telegram.
    
    Args:
        db: Сессия базы данных
        custom_message: Пользовательское текстовое сообщение для добавления к рассылке
        include_active: Включить активных пользователей
        include_blocked: Включить заблокированных пользователей
        regenerate_existing: Перегенерировать логин/пароль для тех, у кого уже есть логин
    
    Returns:
        dict со статистикой: total_users, credentials_generated, messages_sent, failed_users
    """
    # Формируем условия для выборки пользователей
    status_conditions = []
    if include_active:
        status_conditions.append(models.User.status == 'approved')
    if include_blocked:
        status_conditions.append(models.User.status == 'blocked')
    
    if not status_conditions:
        raise ValueError("Необходимо выбрать хотя бы один тип пользователей (активные или заблокированные)")
    
    # Получаем всех пользователей по статусам
    query = select(models.User).where(
        or_(*status_conditions),
        models.User.status != 'deleted',
        models.User.status != 'rejected',
        models.User.telegram_id.isnot(None),
        models.User.telegram_id >= 0  # Исключаем анонимизированных
    )
    
    result = await db.execute(query)
    all_users = result.scalars().all()
    
    total_users = len(all_users)
    credentials_generated = 0
    messages_sent = 0
    failed_users = []
    
    # Обрабатываем каждого пользователя
    for user in all_users:
        login = None
        password = None
        user_credentials_generated = False
        
        try:
            # Проверяем, нужно ли генерировать учетные данные
            if user.login and not regenerate_existing:
                # У пользователя уже есть логин и мы не перегенерируем
                continue
            
            # Генерируем логин
            if not user.login or regenerate_existing:
                base_login = generate_login_from_name(user.first_name, user.last_name, user.id)
                
                # Проверяем уникальность логина
                login = base_login
                counter = 1
                while True:
                    check_result = await db.execute(
                        select(models.User).where(
                            models.User.login == login,
                            models.User.id != user.id
                        )
                    )
                    if check_result.scalar_one_or_none() is None:
                        break
                    login = f"{base_login}{counter}"
                    counter += 1
                
                # Генерируем пароль
                password = generate_random_password(12)
                
                # Устанавливаем учетные данные
                user.login = login
                user.password_hash = get_password_hash(password)
                user.password_plain = password  # Сохраняем пароль в открытом виде для админов
                user.browser_auth_enabled = True
                
                credentials_generated += 1
                user_credentials_generated = True
            else:
                # Используем существующие учетные данные (но пароль не можем восстановить)
                # В этом случае не отправляем сообщение, так как пароль неизвестен
                continue
            
            # Отправляем сообщение через Telegram
            if user.telegram_id and user.telegram_id >= 0:
                message_text = f"🔐 <b>Ваши учетные данные для входа в систему</b>\n\n"
                
                if custom_message:
                    message_text += f"{escape_html(custom_message)}\n\n"
                
                message_text += (
                    f"👤 <b>Логин:</b> <code>{escape_html(user.login)}</code>\n"
                    f"🔑 <b>Пароль:</b> <code>{escape_html(password)}</code>\n\n"
                    f"⚠️ <i>Сохраните эти данные в безопасном месте. Пароль больше не будет показан.</i>"
                )
                
                try:
                    await send_telegram_message(
                        chat_id=user.telegram_id,
                        text=message_text,
                        parse_mode='HTML'
                    )
                    messages_sent += 1
                except Exception as e:
                    logger.error(f"Не удалось отправить сообщение пользователю {user.id} ({user.telegram_id}): {e}")
                    failed_users.append(user.id)
                    if user_credentials_generated:
                        user.login = None
                        user.password_hash = None
                        user.password_plain = None
                        user.browser_auth_enabled = False
                        credentials_generated -= 1

            await _create_notification(
                db, user.id, "system",
                "Учётные данные для входа",
                f"Вам назначены учётные данные для входа через браузер. Логин: {user.login}",
            )
            
        except Exception as e:
            logger.error(f"Ошибка при обработке пользователя {user.id}: {e}")
            failed_users.append(user.id)
            # Откатываем изменения для этого пользователя, если они были сделаны
            if user_credentials_generated:
                user.login = None
                user.password_hash = None
                user.password_plain = None
                user.browser_auth_enabled = False
                credentials_generated -= 1
    
    # Сохраняем все изменения
    await db.commit()
    
    return {
        "total_users": total_users,
        "credentials_generated": credentials_generated,
        "messages_sent": messages_sent,
        "failed_users": failed_users
    }


async def broadcast_announcement_to_users(
    db: AsyncSession,
    subject: str,
    body_plain: str,
    only_browser_users: bool,
    append_login_url: bool,
    include_web_credentials: bool,
    do_send_email: bool,
    do_send_telegram: bool,
    user_ids: Optional[list[int]] = None,
) -> dict:
    """Рассылка сообщения по email и/или Telegram с постатусной отчётностью.

    Если ``user_ids`` указан — отправка идёт только этим пользователям (с теми же
    фильтрами по валидному email / привязке Telegram). Иначе — всем подходящим
    под фильтры.

    Returns:
        Словарь с агрегированными счётчиками и подробным списком ``recipients``
        (один элемент на пару user×channel), а также списком ``failed`` для
        обратной совместимости.
    """
    login_url = None
    if append_login_url:
        raw = (getattr(settings, "WEB_APP_LOGIN_URL", None) or "").strip()
        login_url = raw or None

    sent_ok_email = 0
    sent_ok_telegram = 0
    recipient_count_email = 0
    recipient_count_telegram = 0
    failed: list[dict[str, str]] = []
    recipients_report: list[dict] = []

    user_ids_set: Optional[set[int]] = (
        {int(uid) for uid in user_ids} if user_ids else None
    )

    def _make_entry(user: models.User, channel: str, target: str) -> dict:
        full_name = f"{user.first_name or ''} {user.last_name or ''}".strip()
        return {
            "user_id": user.id,
            "channel": channel,
            "target": target,
            "name": full_name,
            "first_name": user.first_name or "",
            "last_name": user.last_name or "",
            "department": user.department or "",
            "position": user.position or "",
            "phone": user.phone_number or "",
            "email": (user.email or "").strip() or None,
            "telegram_id": user.telegram_id,
            "ok": False,
            "skipped": False,
            "skip_reason": None,
            "error_code": None,
            "reason": None,
            "detail": None,
        }

    def _web_credentials_for_user(user: models.User) -> Optional[dict[str, str]]:
        if not include_web_credentials:
            return None
        login = (user.login or "").strip()
        password = (user.password_plain or "").strip()
        if not login or not password or not bool(user.browser_auth_enabled):
            return None
        email = (user.email or "").strip()
        alternate_login = email if email and is_valid_email(email) else ""
        return {
            "login": login,
            "password": password,
            "alternate_login": alternate_login,
        }

    if do_send_email:
        users = await _fetch_broadcast_recipient_users(
            db,
            only_browser_users=only_browser_users,
            user_ids=user_ids_set,
        )
        recipient_count_email = len(users)
        for user in users:
            to_email = (user.email or "").strip()
            entry = _make_entry(user, "email", to_email)
            try:
                body_html, body_text = build_broadcast_email_content(
                    body_plain,
                    login_url=login_url,
                    web_credentials=_web_credentials_for_user(user),
                )
                ok = await send_email(
                    to_email=to_email,
                    subject=subject,
                    body_html=body_html,
                    body_text=body_text,
                )
                if ok:
                    sent_ok_email += 1
                    entry["ok"] = True
                else:
                    detail = "Не удалось отправить (проверьте SMTP)"
                    entry["error_code"] = "smtp_error"
                    entry["reason"] = human_delivery_reason("smtp_error")
                    entry["detail"] = detail
                    failed.append(
                        {"channel": "email", "target": to_email, "detail": detail}
                    )
            except Exception as exc:
                detail = str(exc)[:500]
                code = classify_smtp_error(detail)
                logger.error(
                    "Ошибка рассылки на %s: %s (code=%s)", to_email, exc, code
                )
                entry["error_code"] = code
                entry["reason"] = human_delivery_reason(code)
                entry["detail"] = detail
                failed.append(
                    {"channel": "email", "target": to_email, "detail": detail}
                )
            recipients_report.append(entry)

    if do_send_telegram:
        users_tg, skipped_no_dialog = await _fetch_broadcast_telegram_users(
            db,
            only_browser_users=only_browser_users,
            user_ids=user_ids_set,
        )
        # Не отсекаем по has_interacted_with_bot заранее: исторически все
        # пользователи проходили /start по инструкции, а фактическую доставку
        # подтверждает только ответ Telegram API. Если Telegram отклонит
        # сообщение (бот заблокирован, chat not found и т.д.), это попадёт в
        # отчёт по получателям ниже.
        recipient_count_telegram = len(users_tg)
        for user in users_tg:
            tid = user.telegram_id
            entry = _make_entry(user, "telegram", str(tid))
            try:
                tg_text = _build_broadcast_telegram_html(
                    subject,
                    body_plain,
                    login_url,
                    web_credentials=_web_credentials_for_user(user),
                )
                await send_telegram_message(
                    chat_id=int(tid),
                    text=tg_text,
                    parse_mode="HTML",
                )
                sent_ok_telegram += 1
                entry["ok"] = True
            except Exception as exc:
                detail = str(exc)[:500]
                code = classify_telegram_error(detail)
                logger.error("Ошибка Telegram-рассылки %s: %s (code=%s)", tid, exc, code)
                entry["error_code"] = code
                entry["reason"] = human_delivery_reason(code)
                entry["detail"] = detail
                failed.append(
                    {"channel": "telegram", "target": str(tid), "detail": detail}
                )
            recipients_report.append(entry)
        for user in skipped_no_dialog:
            entry = _make_entry(
                user,
                "telegram",
                str(user.telegram_id) if user.telegram_id is not None else "",
            )
            entry["skipped"] = True
            entry["skip_reason"] = "no_bot_dialog"
            entry["error_code"] = "no_bot_dialog"
            entry["reason"] = human_delivery_reason("no_bot_dialog")
            entry["detail"] = (
                "Пользователь ни разу не нажимал /start у бота — Telegram "
                "запрещает боту первое сообщение. Попросите написать боту."
            )
            recipients_report.append(entry)

    return {
        "recipient_count_email": recipient_count_email,
        "recipient_count_telegram": recipient_count_telegram,
        "sent_ok_email": sent_ok_email,
        "sent_ok_telegram": sent_ok_telegram,
        "failed": failed,
        "recipients": recipients_report,
    }


async def count_broadcast_email_recipients(
    db: AsyncSession,
    only_browser_users: bool,
    user_ids: Optional[list[int]] = None,
) -> int:
    """Возвращает число получателей массовой email-рассылки (после фильтра по валидному email)."""
    user_ids_set = {int(uid) for uid in user_ids} if user_ids else None
    users = await _fetch_broadcast_recipient_users(
        db,
        only_browser_users=only_browser_users,
        user_ids=user_ids_set,
    )
    return len(users)


async def count_broadcast_telegram_recipients(
    db: AsyncSession,
    only_browser_users: bool,
    user_ids: Optional[list[int]] = None,
) -> int:
    """Число пользователей с Telegram для рассылки (одобрены, есть telegram_id)."""
    user_ids_set = {int(uid) for uid in user_ids} if user_ids else None
    users, _skipped = await _fetch_broadcast_telegram_users(
        db,
        only_browser_users=only_browser_users,
        user_ids=user_ids_set,
    )
    return len(users)


async def _fetch_broadcast_recipient_users(
    db: AsyncSession,
    only_browser_users: bool,
    user_ids: Optional[set[int]] = None,
) -> list[models.User]:
    """Возвращает пользователей для рассылки: одобрены, не удалены/заблокированы, есть валидный email."""
    conditions = [
        models.User.status == "approved",
        models.User.status != "deleted",
        models.User.status != "blocked",
        models.User.email.isnot(None),
    ]
    if only_browser_users:
        conditions.append(models.User.browser_auth_enabled.is_(True))
    if user_ids is not None:
        if not user_ids:
            return []
        conditions.append(models.User.id.in_(user_ids))
    result = await db.execute(select(models.User).where(and_(*conditions)))
    rows = result.scalars().all()
    out: list[models.User] = []
    for user in rows:
        if not user.email:
            continue
        addr = user.email.strip()
        if addr and is_valid_email(addr):
            out.append(user)
    return out


def _build_broadcast_telegram_html(
    subject: str,
    body_plain: str,
    login_url: Optional[str],
    web_credentials: Optional[dict[str, str]] = None,
) -> str:
    """Формирует HTML для Telegram (parse_mode=HTML): тема жирным, текст, опционально ссылка."""
    header = f"<b>{escape_html(subject)}</b>\n\n{escape_html(body_plain)}"
    parts = [header]
    if login_url:
        href = login_url.replace("&", "&amp;")
        parts.append(f'<a href="{href}">Ссылка для входа</a>')
    if web_credentials:
        credentials_lines = [
            "<b>Данные для веб-входа</b>",
            f"Логин: <code>{escape_html(web_credentials.get('login') or '')}</code>",
        ]
        alternate_login = web_credentials.get("alternate_login") or ""
        if alternate_login:
            credentials_lines.append(
                f"Альтернативный логин: <code>{escape_html(alternate_login)}</code>"
            )
        credentials_lines.append(
            f"Пароль: <code>{escape_html(web_credentials.get('password') or '')}</code>"
        )
        parts.append("\n".join(credentials_lines))
    return "\n\n".join(parts)


async def _fetch_broadcast_telegram_users(
    db: AsyncSession,
    only_browser_users: bool,
    user_ids: Optional[set[int]] = None,
) -> tuple[list[models.User], list[models.User]]:
    """Возвращает пользователей для Telegram-рассылки и пустой список skipped.

    ``has_interacted_with_bot`` больше не используется как блокирующий фильтр:
    существующим пользователям флаг будет проставлен миграцией, а реальная
    доставляемость определяется ответом Telegram API во время рассылки.
    """
    conditions = [
        models.User.status == "approved",
        models.User.status != "deleted",
        models.User.status != "blocked",
        models.User.telegram_id.isnot(None),
        models.User.telegram_id >= 0,
    ]
    if only_browser_users:
        conditions.append(models.User.browser_auth_enabled.is_(True))
    if user_ids is not None:
        if not user_ids:
            return [], []
        conditions.append(models.User.id.in_(user_ids))
    result = await db.execute(select(models.User).where(and_(*conditions)))
    rows = list(result.scalars().all())
    return rows, []


async def fetch_broadcast_eligible_users(
    db: AsyncSession,
    only_browser_users: bool,
) -> list[dict]:
    """Возвращает список кандидатов на рассылку с признаками доступности каналов.

    Используется фронтом для экрана выбора получателей: показывает email/имя/
    Telegram-id, плюс флаги ``email_available`` / ``telegram_available`` /
    ``telegram_no_dialog``.
    """
    conditions = [
        models.User.status == "approved",
        models.User.status != "deleted",
        models.User.status != "blocked",
    ]
    if only_browser_users:
        conditions.append(models.User.browser_auth_enabled.is_(True))
    result = await db.execute(
        select(models.User)
        .where(and_(*conditions))
        .order_by(models.User.last_name, models.User.first_name)
    )
    rows = result.scalars().all()
    out: list[dict] = []
    for user in rows:
        addr = (user.email or "").strip()
        email_ok = bool(addr) and is_valid_email(addr)
        tg_id = user.telegram_id
        has_real_tg = tg_id is not None and tg_id >= 0
        has_dialog = bool(getattr(user, "has_interacted_with_bot", False))
        out.append(
            {
                "id": user.id,
                "first_name": user.first_name or "",
                "last_name": user.last_name or "",
                "email": addr if email_ok else (user.email or None),
                "telegram_id": tg_id if has_real_tg else None,
                "department": user.department or "",
                "position": user.position or "",
                "browser_auth_enabled": bool(user.browser_auth_enabled),
                "email_available": email_ok,
                "telegram_available": has_real_tg,
                "telegram_no_dialog": has_real_tg and not has_dialog,
            }
        )
    return out


# --- ДОБАВЬ ЭТУ НОВУЮ ФУНКЦИЮ В КОНЕЦ ФАЙЛА ---
async def get_leaderboards_status(db: AsyncSession):
    """Проверяет, какие из рейтингов не пусты."""
    
    periods = {
        'current_month': (
            datetime.utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0),
            datetime.utcnow()
        ),
        'last_month': (
            (datetime.utcnow().replace(day=1) - timedelta(days=1)).replace(day=1, hour=0, minute=0, second=0, microsecond=0),
            datetime.utcnow().replace(day=1) - timedelta(seconds=1)
        ),
        'all_time': (None, None)
    }
    
    statuses = []
    
    for period_key, (start_date, end_date) in periods.items():
        # Проверяем для "получателей"
        query_received = select(func.count(models.Transaction.id))
        if start_date and end_date:
            query_received = query_received.where(models.Transaction.timestamp.between(start_date, end_date))
        count_received = await db.scalar(query_received)
        statuses.append({ "id": f"{period_key}_received", "has_data": count_received > 0 })

        # Проверяем для "отправителей" (щедрость)
        query_sent = select(func.count(models.Transaction.id))
        if start_date and end_date:
            query_sent = query_sent.where(models.Transaction.timestamp.between(start_date, end_date))
        count_sent = await db.scalar(query_sent)
        statuses.append({ "id": f"{period_key}_sent", "has_data": count_sent > 0 })
            
    return statuses

# --- НАЧАЛО: НОВЫЕ ФУНКЦИИ ДЛЯ СТАТИСТИКИ ---

# Вспомогательная функция, чтобы не дублировать код
def _prepare_dates(
    start_date: Optional[date],
    end_date: Optional[date],
) -> tuple[datetime, datetime]:
    """Календарные даты админки → полуинтервал [start, end) в naive UTC.

    День «15.09» считается по Europe/Moscow (00:00–24:00 МСК), потому что
    timestamps в БД хранятся как UTC, а бизнес-день у команды — московский.
    """
    msk = _TRANSFER_LIMIT_TZ
    if end_date is None:
        end_date = datetime.now(msk).date()
    if start_date is None:
        start_date = end_date - timedelta(days=30)

    start_msk = datetime(
        start_date.year,
        start_date.month,
        start_date.day,
        tzinfo=msk,
    )
    end_msk = datetime(
        end_date.year,
        end_date.month,
        end_date.day,
        tzinfo=msk,
    ) + timedelta(days=1)
    start_utc = start_msk.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    end_utc = end_msk.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    return start_utc, end_utc


def _timestamp_in_range(column, start_utc: datetime, end_utc: datetime):
    """Фильтр timestamp в полуинтервале [start_utc, end_utc)."""
    return and_(column >= start_utc, column < end_utc)

def _statistics_user_status_filter():
    """
    Пользователи, учитываемые в статистике: только живые одобренные.

    Исключает pending, rejected, deleted, blocked и анонимизированные записи
    (у удалённых telegram_id отрицательный).
    """
    return and_(
        models.User.status == "approved",
        or_(
            models.User.telegram_id.is_(None),
            models.User.telegram_id > 0,
        ),
    )


async def _count_active_senders_between(
    db: AsyncSession,
    since: datetime,
    until: datetime,
) -> int:
    """Уникальные отправители «спасибо» в интервале [since, until)."""
    query = (
        select(models.Transaction.sender_id)
        .join(models.User, models.User.id == models.Transaction.sender_id)
        .where(
            models.Transaction.timestamp >= since,
            models.Transaction.timestamp < until,
            _statistics_user_status_filter(),
        )
        .distinct()
    )
    sender_ids = (await db.execute(query)).scalars().all()
    return len(set(sender_ids))


async def _dashboard_activity_period_stats(
    db: AsyncSession,
    period_days: int,
    period_label: str,
    total_users: int,
) -> dict:
    """Активность за period_days и изменение к прошлой неделе."""
    now = datetime.utcnow()
    since = now - timedelta(days=period_days)
    active_users = await _count_active_senders_between(db, since, now)
    inactive_users = max(total_users - active_users, 0)
    active_percent = round(active_users / total_users * 100, 1) if total_users else 0.0

    prev_since = since - timedelta(days=7)
    prev_until = now - timedelta(days=7)
    prev_active = await _count_active_senders_between(db, prev_since, prev_until)
    week_change_percent: Optional[float]
    if prev_active > 0:
        week_change_percent = round((active_users - prev_active) / prev_active * 100, 1)
    elif active_users > 0:
        week_change_percent = 100.0
    else:
        week_change_percent = 0.0

    return {
        "period_days": period_days,
        "period_label": period_label,
        "active_users": active_users,
        "inactive_users": inactive_users,
        "active_percent": active_percent,
        "week_change_percent": week_change_percent,
    }


async def get_dashboard_statistics(
    db: AsyncSession,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> dict:
    """Метрики для вкладки «Дашборд» в админке."""
    start_utc, end_utc = _prepare_dates(start_date, end_date)

    total_users = (await db.execute(
        select(func.count(models.User.id)).where(_statistics_user_status_filter())
    )).scalar_one()

    active_senders_q = (
        select(models.Transaction.sender_id)
        .join(models.User, models.User.id == models.Transaction.sender_id)
        .where(
            _timestamp_in_range(models.Transaction.timestamp, start_utc, end_utc),
            _statistics_user_status_filter(),
        )
        .distinct()
    )
    active_senders_ids = (await db.execute(active_senders_q)).scalars().all()
    active_users_count = len(set(active_senders_ids))

    # Только переводы «спасибо» от одобренных сотрудников за московский период.
    transactions_count = (await db.execute(
        select(func.count(models.Transaction.id))
        .join(models.User, models.User.id == models.Transaction.sender_id)
        .where(
            _timestamp_in_range(models.Transaction.timestamp, start_utc, end_utc),
            _statistics_user_status_filter(),
        )
    )).scalar_one()

    total_balance = await get_total_balance(db)

    store_purchases_count = (await db.execute(
        select(func.count(models.Purchase.id))
    )).scalar_one()

    total_store_spent = (await db.execute(
        select(func.sum(models.MarketItem.price))
        .join(models.Purchase, models.Purchase.item_id == models.MarketItem.id)
    )).scalar_one_or_none() or 0

    popular_rows = await get_popular_items_stats(db, limit=3)
    top_store_items = [
        {"name": row[0].name, "purchase_count": row.purchase_count}
        for row in popular_rows
    ]

    activity_by_period = []
    for period_days, period_label in ((7, "7 дней"), (30, "1 месяц"), (90, "3 месяца")):
        activity_by_period.append(
            await _dashboard_activity_period_stats(db, period_days, period_label, total_users)
        )

    import fair_play_service
    fair_play_counts = await fair_play_service.get_fair_play_dashboard_counts(db)

    return {
        "total_users": total_users,
        "active_users_count": active_users_count,
        "transactions_count": transactions_count,
        "total_balance": total_balance,
        "store_purchases_count": store_purchases_count,
        "total_store_spent": total_store_spent,
        "top_store_items": top_store_items,
        "activity_by_period": activity_by_period,
        **fair_play_counts,
    }

async def get_general_statistics(db: AsyncSession, start_date: Optional[date] = None, end_date: Optional[date] = None):
    """Сводные метрики (совместимость со сводным Excel-отчётом)."""
    dashboard = await get_dashboard_statistics(db, start_date, end_date)
    return {
        "new_users_count": dashboard["total_users"],
        "active_users_count": dashboard["active_users_count"],
        "transactions_count": dashboard["transactions_count"],
        "store_purchases_count": dashboard["store_purchases_count"],
        "total_turnover": dashboard["total_balance"],
        "total_store_spent": dashboard["total_store_spent"],
    }

async def get_hourly_activity_stats(db: AsyncSession, start_date: Optional[date] = None, end_date: Optional[date] = None):
    start_utc, end_utc = _prepare_dates(start_date, end_date)

    moscow_time = models.Transaction.timestamp.op("AT TIME ZONE")('UTC').op("AT TIME ZONE")('Europe/Moscow')

    query = (
        select(
            extract('hour', moscow_time).label('hour'),
            func.count(models.Transaction.id).label('transaction_count')
        )
        .join(models.User, models.User.id == models.Transaction.sender_id)
        .filter(
            _timestamp_in_range(models.Transaction.timestamp, start_utc, end_utc),
            _statistics_user_status_filter(),
        )
        .group_by(extract('hour', moscow_time))
    )
    result = await db.execute(query)
    activity = result.all()
    hourly_stats = {hour: 0 for hour in range(24)}
    for row in activity:
        if row.hour is not None: hourly_stats[row.hour] = row.transaction_count
    return hourly_stats

async def get_login_activity_stats(db: AsyncSession, start_date: Optional[date] = None, end_date: Optional[date] = None):
    start_utc, end_utc = _prepare_dates(start_date, end_date)

    moscow_time = models.User.last_login_date.op("AT TIME ZONE")('UTC').op("AT TIME ZONE")('Europe/Moscow')

    query = (
        select(
            extract('hour', moscow_time).label('hour'),
            func.count(models.User.id).label('login_count')
        )
        .filter(
            models.User.last_login_date.isnot(None),  # Исключаем пользователей без логина
            _timestamp_in_range(models.User.last_login_date, start_utc, end_utc),
            _statistics_user_status_filter(),
        )
        .group_by(extract('hour', moscow_time))
    )
    result = await db.execute(query)
    activity = result.all()
    hourly_stats = {hour: 0 for hour in range(24)}
    for row in activity:
        if row.hour is not None: hourly_stats[row.hour] = row.login_count
    return hourly_stats
    
async def get_user_engagement_stats(db: AsyncSession, start_date: Optional[date] = None, end_date: Optional[date] = None, limit: int = 5):
    if end_date is None and start_date is None:
        end_date = datetime.now(_TRANSFER_LIMIT_TZ).date()
        start_date = end_date - timedelta(days=365 * 5)
    start_utc, end_utc = _prepare_dates(start_date, end_date)

    query_senders = (
        select(models.User, func.count(models.Transaction.id).label('sent_count'))
        .join(models.Transaction, models.User.id == models.Transaction.sender_id)
        .filter(
            _timestamp_in_range(models.Transaction.timestamp, start_utc, end_utc),
            _statistics_user_status_filter(),
        )
        .group_by(models.User.id)
        .order_by(func.count(models.Transaction.id).desc()).limit(limit)
    )
    top_senders = (await db.execute(query_senders)).all()

    query_receivers = (
        select(models.User, func.count(models.Transaction.id).label('received_count'))
        .join(models.Transaction, models.User.id == models.Transaction.receiver_id)
        .filter(
            _timestamp_in_range(models.Transaction.timestamp, start_utc, end_utc),
            _statistics_user_status_filter(),
        )
        .group_by(models.User.id)
        .order_by(func.count(models.Transaction.id).desc()).limit(limit)
    )
    top_receivers = (await db.execute(query_receivers)).all()
    
    return {"top_senders": top_senders, "top_receivers": top_receivers}

async def get_popular_items_stats(db: AsyncSession, start_date: Optional[date] = None, end_date: Optional[date] = None, limit: int = 10):
    if end_date is None and start_date is None:
        end_date = datetime.now(_TRANSFER_LIMIT_TZ).date()
        start_date = end_date - timedelta(days=365 * 5)
    start_utc, end_utc = _prepare_dates(start_date, end_date)

    # INNER JOIN — только товары с покупками в периоде
    query = (
        select(models.MarketItem, func.count(models.Purchase.id).label('purchase_count'))
        .join(
            models.Purchase,
            and_(
                models.MarketItem.id == models.Purchase.item_id,
                _timestamp_in_range(models.Purchase.timestamp, start_utc, end_utc),
            )
        )
        .options(selectinload(models.MarketItem.codes))
        .group_by(models.MarketItem.id)
        .order_by(func.count(models.Purchase.id).desc())
        .limit(limit)
    )
    return (await db.execute(query)).all()

async def get_inactive_users(
    db: AsyncSession,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    period_days: Optional[int] = None,
):
    """Неактивные = одобренные, не отправлявшие «спасибо» за период.

    В статистику входят только ``status=approved`` (не pending / rejected /
    blocked / deleted и не анонимизированные с отрицательным telegram_id).

    При ``period_days`` (вкладки 7 / 30 / 90) — скользящие последние N суток
    (как в соотношении активных); множества накопительные:
    не слал 90 дней ⊆ не слал 30 дней ⊆ не слал 7 дней.
    """
    if period_days is not None:
        period_days = max(1, min(int(period_days), 365))
        end_utc = datetime.utcnow()
        start_utc = end_utc - timedelta(days=period_days)
    else:
        start_utc, end_utc = _prepare_dates(start_date, end_date)

    active_senders_q = (
        select(models.Transaction.sender_id)
        .join(models.User, models.User.id == models.Transaction.sender_id)
        .filter(
            _timestamp_in_range(models.Transaction.timestamp, start_utc, end_utc),
            _statistics_user_status_filter(),
        )
        .distinct()
    )
    active_senders = (await db.execute(active_senders_q)).scalars().all()
    active_user_ids = set(active_senders)

    inactive_filter = select(models.User).filter(_statistics_user_status_filter())
    if not active_user_ids:
        return (await db.execute(inactive_filter)).scalars().all()

    return (await db.execute(
        inactive_filter.filter(models.User.id.notin_(active_user_ids))
    )).scalars().all()


async def get_total_balance(db: AsyncSession):
    total = (await db.execute(
        select(func.sum(models.User.balance)).where(_statistics_user_status_filter())
    )).scalar_one_or_none()
    return total or 0

async def get_active_user_ratio(db: AsyncSession, period_days: int = 30):
    """Активные = отправляли хотя бы 1 «спасибо» за period_days."""
    period_days = max(1, min(int(period_days or 30), 365))
    since = datetime.utcnow() - timedelta(days=period_days)

    total_users = (await db.execute(
        select(func.count(models.User.id)).where(_statistics_user_status_filter())
    )).scalar_one()

    active_senders_q = (
        select(models.Transaction.sender_id)
        .join(models.User, models.User.id == models.Transaction.sender_id)
        .where(
            models.Transaction.timestamp >= since,
            _statistics_user_status_filter(),
        )
        .distinct()
    )
    active_senders = (await db.execute(active_senders_q)).scalars().all()
    active_user_ids_count = len(set(active_senders))
    inactive_users_count = max(total_users - active_user_ids_count, 0)
    return {
        "active_users": active_user_ids_count,
        "inactive_users": inactive_users_count,
        "period_days": period_days,
        "total_users": total_users,
    }

async def get_average_session_duration(db: AsyncSession, start_date: Optional[date] = None, end_date: Optional[date] = None):
    start_utc, end_utc = _prepare_dates(start_date, end_date)

    session_duration = func.extract('epoch', models.UserSession.last_seen - models.UserSession.session_start)

    query = (
        select(func.avg(session_duration))
        .join(models.User, models.User.id == models.UserSession.user_id)
        .filter(
            _timestamp_in_range(models.UserSession.session_start, start_utc, end_utc),
            _statistics_user_status_filter(),
        )
    )

    average_seconds = (await db.execute(query)).scalar_one_or_none() or 0
    average_minutes = round(average_seconds / 60, 2)

    return {"average_duration_minutes": average_minutes}

# --- НОВАЯ ФУНКЦИЯ ДЛЯ ОБУЧЕНИЯ ---

async def mark_onboarding_as_seen(db: AsyncSession, user_id: int):
    """Отмечает, что пользователь прошел обучение."""
    user = await db.get(models.User, user_id)
    if user:
        user.has_seen_onboarding = True
        await db.commit()
        await db.refresh(user)
    return user

async def mark_user_interacted_with_bot(db: AsyncSession, user_id: int):
    """Отмечает, что пользователь взаимодействовал с ботом."""
    user = await db.get(models.User, user_id)
    if user:
        user.has_interacted_with_bot = True
        await db.commit()
        await db.refresh(user)
    return user

# --- НАЧАЛО БЛОКА: Возвращаем функции для работы с сессиями ---

def _apply_client_profile_to_user(
    user: models.User,
    client_platform: Optional[str],
    client_shell: Optional[str],
) -> None:
    """Обновляет снимок платформы пользователя."""
    if client_platform:
        user.last_client_platform = client_platform
    if client_shell:
        user.last_client_shell = client_shell
        if client_shell == 'ios-pwa':
            user.has_ios_pwa = True
        if client_shell == 'android-app':
            user.has_android_app = True


async def start_user_session(
    db: AsyncSession,
    user_id: int,
    client_platform: Optional[str] = None,
    client_shell: Optional[str] = None,
) -> models.UserSession:
    """Создает новую запись о сессии для пользователя."""
    new_session = models.UserSession(
        user_id=user_id,
        client_platform=client_platform,
        client_shell=client_shell,
    )
    db.add(new_session)

    user = await db.get(models.User, user_id)
    if user:
        _apply_client_profile_to_user(user, client_platform, client_shell)

    await db.commit()
    await db.refresh(new_session)
    return new_session


CLIENT_PLATFORM_CATEGORY_ORDER = (
    'ios_pwa',
    'android_app',
    'mobile_browser',
    'desktop',
    'telegram',
    'unknown',
)

CLIENT_PLATFORM_CATEGORY_LABELS = {
    'ios_pwa': 'iOS: на главный экран',
    'android_app': 'Android: приложение',
    'mobile_browser': 'Мобильный браузер',
    'desktop': 'ПК',
    'telegram': 'Telegram Mini App',
    'unknown': 'Неизвестно',
}


def _format_user_full_name(user: models.User) -> str:
    """Собирает ФИО для отчётов."""
    parts = [user.first_name or '', user.last_name or '']
    return ' '.join(part for part in parts if part).strip() or f'id:{user.id}'


def _resolve_client_platform_category(user: models.User) -> str:
    """Определяет основную категорию клиента для списков и Excel."""
    shell = (user.last_client_shell or '').strip()
    platform = (user.last_client_platform or '').strip()

    if user.has_ios_pwa or shell == 'ios-pwa':
        return 'ios_pwa'
    if user.has_android_app or shell == 'android-app':
        return 'android_app'
    if shell in {'ios-browser', 'android-browser'}:
        return 'mobile_browser'
    if shell == 'telegram':
        return 'telegram'
    if platform == 'desktop' or shell == 'browser':
        return 'desktop'
    if platform in {'ios', 'android'}:
        return 'mobile_browser'
    return 'unknown'


def _resolve_client_platform_label(user: models.User) -> str:
    """Человекочитаемая платформа для Excel."""
    category = _resolve_client_platform_category(user)
    return CLIENT_PLATFORM_CATEGORY_LABELS.get(category, 'Неизвестно')


async def get_client_platform_users(db: AsyncSession) -> list[dict]:
    """Список одобренных пользователей с платформой для UI и Excel."""
    result = await db.execute(
        select(models.User)
        .where(_statistics_user_status_filter())
        .order_by(models.User.last_name, models.User.first_name, models.User.id)
    )
    users = result.scalars().all()
    rows: list[dict] = []
    for user in users:
        category = _resolve_client_platform_category(user)
        rows.append({
            'id': user.id,
            'full_name': _format_user_full_name(user),
            'phone_number': user.phone_number or '',
            'email': user.email or '',
            'position': user.position or '',
            'platform_label': _resolve_client_platform_label(user),
            'category': category,
        })
    return rows


async def get_employee_users_for_export(db: AsyncSession) -> list[models.User]:
    """Сотрудники для выгрузки: одобренные и заблокированные (без pending/rejected/deleted)."""
    result = await db.execute(
        select(models.User)
        .where(models.User.status.in_(('approved', 'blocked')))
        .order_by(models.User.last_name, models.User.first_name, models.User.id)
    )
    return list(result.scalars().all())


async def get_client_statistics(db: AsyncSession) -> dict:
    """Статистика платформ и установок по снимку users."""
    base_filter = _statistics_user_status_filter()

    total_users = (await db.execute(
        select(func.count(models.User.id)).where(base_filter)
    )).scalar_one()

    async def _count_platform(platform: str) -> int:
        return (await db.execute(
            select(func.count(models.User.id)).where(base_filter, models.User.last_client_platform == platform)
        )).scalar_one()

    desktop = await _count_platform('desktop')
    ios = await _count_platform('ios')
    android = await _count_platform('android')
    known = desktop + ios + android

    ios_pwa = (await db.execute(
        select(func.count(models.User.id)).where(base_filter, models.User.has_ios_pwa.is_(True))
    )).scalar_one()

    android_app = (await db.execute(
        select(func.count(models.User.id)).where(base_filter, models.User.has_android_app.is_(True))
    )).scalar_one()

    fcm_android_users = (await db.execute(
        select(func.count(func.distinct(models.AndroidFcmToken.user_id)))
        .join(models.User, models.User.id == models.AndroidFcmToken.user_id)
        .where(base_filter, models.AndroidFcmToken.is_active.is_(True))
    )).scalar_one()
    android_app = max(android_app, fcm_android_users or 0)

    shell_keys = {
        'browser': 'browser',
        'ios-pwa': 'ios_pwa',
        'android-app': 'android_app',
        'android-browser': 'android_browser',
        'ios-browser': 'ios_browser',
        'telegram': 'telegram',
    }
    shell_counts = {key: 0 for key in shell_keys.values()}
    shell_counts['other'] = 0

    shell_rows = (await db.execute(
        select(models.User.last_client_shell, func.count(models.User.id))
        .where(base_filter, models.User.last_client_shell.isnot(None))
        .group_by(models.User.last_client_shell)
    )).all()

    for shell_value, count in shell_rows:
        mapped = shell_keys.get(shell_value)
        if mapped:
            shell_counts[mapped] += count
        else:
            shell_counts['other'] += count

    users = await get_client_platform_users(db)

    return {
        "total_users": total_users,
        "by_platform": {
            "desktop": desktop,
            "ios": ios,
            "android": android,
            "unknown": max(total_users - known, 0),
        },
        "by_shell": shell_counts,
        "installs": {
            "ios_pwa": ios_pwa,
            "android_app": android_app,
        },
        "users": users,
    }


async def get_active_senders_stats(db: AsyncSession, period_days: int = 30) -> dict:
    """Пользователи, отправившие хотя бы 1 «спасибо» за period_days."""
    period_days = max(1, min(int(period_days or 30), 365))
    since = datetime.utcnow() - timedelta(days=period_days)

    query = (
        select(
            models.User,
            func.count(models.Transaction.id).label('sent_count'),
            func.max(models.Transaction.timestamp).label('last_sent_at'),
        )
        .join(models.Transaction, models.User.id == models.Transaction.sender_id)
        .where(
            models.Transaction.timestamp >= since,
            _statistics_user_status_filter(),
        )
        .group_by(models.User.id)
        .order_by(func.count(models.Transaction.id).desc(), models.User.last_name, models.User.first_name)
    )
    rows = (await db.execute(query)).all()
    senders = [
        {
            "user": row[0],
            "sent_count": row.sent_count,
            "last_sent_at": row.last_sent_at,
        }
        for row in rows
    ]
    return {
        "period_days": period_days,
        "total_active": len(senders),
        "senders": senders,
    }

async def ping_user_session(db: AsyncSession, session_id: int) -> Optional[models.UserSession]:
    """Обновляет время 'last_seen' для существующей сессии."""
    result = await db.execute(select(models.UserSession).filter(models.UserSession.id == session_id))
    session = result.scalar_one_or_none()
    
    if session:
        session.last_seen = datetime.utcnow()
        await db.commit()
        await db.refresh(session)
    
    return session

def _leaderboard_banner_user_payload(rank_index: int, item: dict) -> dict:
    """Формирует JSON пользователя для баннера рейтинга с корректным avatar URL."""
    from avatar_service import resolve_public_avatar_url

    user = item["user"]
    return {
        "rank": rank_index + 1,
        "id": user.id,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "telegram_photo_url": resolve_public_avatar_url(user) or user.telegram_photo_url,
        "total_received": item["total_received"],
    }


async def generate_monthly_leaderboard_banners(db: AsyncSession):
    """
    Создает баннеры для Топ-3 прошлого месяца (получатели и отправители).
    Удаляет старые баннеры рейтинга.
    """
    
    # 1. Удаляем все старые баннеры рейтинга
    await db.execute(
        delete(models.Banner).where(
            models.Banner.banner_type.in_(['leaderboard_receivers', 'leaderboard_senders'])
        )
    )
    
    # 2. Получаем Топ-3 Получателей (за прошлый месяц)
    try:
        top_receivers_data = await get_leaderboard_data(
            db, 
            period='last_month', 
            leaderboard_type='received'
        )
        
        top_3_receivers = [
            _leaderboard_banner_user_payload(i, item)
            for i, item in enumerate(top_receivers_data[:3])
        ]

        # 4. Создаем новый баннер для Получателей (если есть данные)
        if top_3_receivers:
            receivers_banner = models.Banner(
                banner_type='leaderboard_receivers',
                position='main', # Чтобы был в главном слайдере
                is_active=True,
                link_url='/leaderboard', # Фронтенд поймет этот "внутренний" URL
                data={"users": top_3_receivers}
            )
            db.add(receivers_banner)

    except Exception as e:
        print(f"Failed to generate 'receivers' leaderboard banner: {e}")

    # 5. Получаем Топ-3 Отправителей (Щедрость, за прошлый месяц)
    try:
        top_senders_data = await get_leaderboard_data(
            db, 
            period='last_month', # <-- Убедись, что твоя функция get_leaderboard_data
                                 #     корректно работает с 'last_month' для 'sent'
            leaderboard_type='sent'
        )
        
        top_3_senders = [
            _leaderboard_banner_user_payload(i, item)
            for i, item in enumerate(top_senders_data[:3])
        ]

        # 6. Создаем новый баннер для Отправителей (если есть данные)
        if top_3_senders:
            senders_banner = models.Banner(
                banner_type='leaderboard_senders',
                position='main',
                is_active=True,
                link_url='/leaderboard', # TODO: Можно уточнить ссылку, если рейтинг щедрости отдельно
                data={"users": top_3_senders}
            )
            db.add(senders_banner)

    except Exception as e:
        print(f"Failed to generate 'senders' leaderboard banner: {e}")

    # 7. Сохраняем все изменения (удаление старых, добавление новых)
    await db.commit()
    print("Monthly leaderboard banners generated successfully.")

# --- CRUD ОПЕРАЦИИ ДЛЯ STATIX BONUS (витрина Teams Bonus) ---
TEAMS_BONUS_SHOP_DEFAULTS: dict[str, object] = {
    "name": "Бонусы Teams Bonus",
    "description": "Обмен спасибок на бонусы карты Teams Bonus",
    "thanks_to_statix_rate": 10,
    "min_bonus_per_step": 100,
    "max_bonus_per_step": 10000,
    "bonus_step": 100,
}


def _patch_statix_bonus_timestamps(item: models.StatixBonusItem) -> models.StatixBonusItem:
    """Гарантирует даты для сериализации API (старые строки БД могли быть без них)."""
    now = datetime.utcnow()
    if item.created_at is None:
        item.created_at = now
    if item.updated_at is None:
        item.updated_at = now
    return item


async def get_statix_bonus_item(db: AsyncSession):
    """Получить активный товар Statix Bonus."""
    result = await db.execute(
        select(models.StatixBonusItem).where(models.StatixBonusItem.is_active == True)
    )
    item = result.scalars().first()
    if item is None:
        return None
    return _patch_statix_bonus_timestamps(item)


async def get_any_statix_bonus_item(db: AsyncSession):
    """Получить товар Statix Bonus независимо от is_active (для админки)."""
    result = await db.execute(
        select(models.StatixBonusItem).order_by(models.StatixBonusItem.id.desc())
    )
    item = result.scalars().first()
    if item is None:
        return None
    return _patch_statix_bonus_timestamps(item)


async def create_statix_bonus_item(db: AsyncSession, item_data: dict):
    """Создать товар Statix Bonus."""
    now = datetime.utcnow()
    payload = {**item_data}
    payload.setdefault("created_at", now)
    payload.setdefault("updated_at", now)
    db_item = models.StatixBonusItem(**payload)
    db.add(db_item)
    await db.commit()
    await db.refresh(db_item)
    return _patch_statix_bonus_timestamps(db_item)


async def get_or_create_statix_bonus_settings(db: AsyncSession) -> models.StatixBonusItem:
    """Настройки для админки: последняя запись или неактивный черновик по умолчанию."""
    item = await get_any_statix_bonus_item(db)
    if item:
        return _patch_statix_bonus_timestamps(item)
    return await create_statix_bonus_item(
        db,
        {**TEAMS_BONUS_SHOP_DEFAULTS, "is_active": False},
    )


async def update_statix_bonus_item(db: AsyncSession, item_id: int, item_data: dict):
    """Обновить товар Statix Bonus (включая is_active=False)."""
    result = await db.execute(
        select(models.StatixBonusItem).where(models.StatixBonusItem.id == item_id)
    )
    db_item = result.scalars().first()
    if not db_item:
        return None

    for key, value in item_data.items():
        setattr(db_item, key, value)

    await db.commit()
    await db.refresh(db_item)
    return _patch_statix_bonus_timestamps(db_item)


async def set_statix_bonus_active(db: AsyncSession, *, is_active: bool) -> models.StatixBonusItem:
    """
    Включить или выключить товар Statix Bonus.

    При включении активным остаётся только последний товар; остальные гасятся.
    Если записей нет — создаётся базовая с нужным статусом.
    """
    items_result = await db.execute(
        select(models.StatixBonusItem).order_by(models.StatixBonusItem.id.desc())
    )
    items = list(items_result.scalars().all())

    if not items:
        return await create_statix_bonus_item(
            db,
            {**TEAMS_BONUS_SHOP_DEFAULTS, "is_active": is_active},
        )

    primary = items[0]
    for item in items:
        item.is_active = bool(is_active) if item.id == primary.id else False

    primary.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(primary)
    return _patch_statix_bonus_timestamps(primary)


def _normalize_statix_phone(phone_number: Optional[str]) -> str:
    digits = re.sub(r"\D", "", phone_number or "")
    if not digits:
        raise ValueError("У пользователя не указан номер телефона для начисления Statix бонусов")

    if len(digits) == 10:
        digits = f"7{digits}"
    elif len(digits) == 11:
        if digits.startswith("8"):
            digits = f"7{digits[1:]}"
        elif not digits.startswith("7"):
            raise ValueError("Некорректный формат номера телефона для начисления Statix бонусов")
    else:
        raise ValueError("Некорректный формат номера телефона для начисления Statix бонусов")

    return digits


def _extract_statix_error_message(response: Optional[httpx.Response]) -> str:
    if response is None:
        return "неизвестная ошибка"

    try:
        payload = response.json()
    except ValueError:
        payload = None

    if isinstance(payload, dict):
        for key in ("message", "error", "detail", "description"):
            value = payload.get(key)
            if value:
                return str(value)
    return response.text or "неизвестная ошибка"


async def _send_statix_bonus_request(phone: str, bonus_amount: int, card_number: str) -> Optional[dict]:
    payload = {
        "action": settings.STATIX_BONUS_ACTION,
        "bonus_points": bonus_amount,
        "card_number": card_number,
        "credentials": {
            "login": settings.STATIX_BONUS_LOGIN,
            "password": settings.STATIX_BONUS_PASSWORD,
        },
        "restaurant": {
            "name": settings.STATIX_BONUS_RESTAURANT_NAME,
        },
    }

    timeout_seconds = settings.STATIX_BONUS_TIMEOUT_SECONDS or 10

    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds)) as client:
        try:
            response = await client.post(
                settings.STATIX_BONUS_API_URL,
                json=payload,
                headers={"Content-Type": "application/json"},
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            message = _extract_statix_error_message(exc.response)
            logger.error(
                "Statix Bonus API HTTP error (status=%s): %s", exc.response.status_code if exc.response else "?", message
            )
            raise ValueError(f"Statix Bonus API вернул ошибку: {message}") from exc
        except httpx.RequestError as exc:
            logger.error("Statix Bonus API недоступен: %s", exc, exc_info=True)
            raise ValueError("Statix Bonus API недоступен, попробуйте позже.") from exc

    try:
        data = response.json()
    except ValueError:
        data = None

    if isinstance(data, dict):
        status_value = str(data.get("status", "")).lower()
        if status_value and status_value not in {"ok", "success", "done"}:
            message = data.get("message") or data.get("error") or str(data)
            logger.error("Statix Bonus API вернул ошибочный статус: %s", message)
            raise ValueError(f"Statix Bonus API вернул ошибку: {message}")

    return data if isinstance(data, dict) else None


async def create_statix_bonus_purchase(db: AsyncSession, user: models.User, bonus_amount: int):
    """Создать покупку бонусов (Teams Bonus или legacy Statix)."""
    import teams_bonus_client

    statix_item = await get_statix_bonus_item(db)
    if not statix_item:
        raise ValueError("Statix Bonus товар не настроен")

    thanks_cost = (bonus_amount / 100) * statix_item.thanks_to_statix_rate
    use_teams = teams_bonus_client.teams_bonus_configured()

    if use_teams:
        card = await teams_bonus_client.fetch_teams_bonus_card(user.id)
        if not card.get("linked"):
            raise ValueError(
                "Карта Teams Bonus не привязана. Обратитесь к HR для коннекта по ID Спасибо."
            )
    elif not user.card_barcode:
        raise ValueError("Для покупки бонусов Statix необходимо добавить карту Statix в профиль")

    if user.balance < thanks_cost:
        raise ValueError("Недостаточно спасибок для покупки")

    formatted_phone = ""
    if not use_teams:
        formatted_phone = _normalize_statix_phone(user.phone_number)

    product_label = "Teams Bonus" if use_teams else "Statix"
    original_balance = user.balance
    idempotency_key = f"spasibo:{user.id}:{uuid.uuid4().hex}"

    try:
        user.balance -= thanks_cost
        if use_teams:
            await teams_bonus_client.redeem_teams_bonus(
                user.id,
                int(bonus_amount),
                idempotency_key=idempotency_key,
                comment=f"Спасибо: обмен {thanks_cost} спасибок → {bonus_amount} бонусов",
            )
        else:
            await _send_statix_bonus_request(formatted_phone, bonus_amount, user.card_barcode)

        await db.commit()
        await db.refresh(user)
    except teams_bonus_client.TeamsBonusError as exc:
        await db.rollback()
        user.balance = original_balance
        raise ValueError(exc.message) from exc
    except ValueError:
        await db.rollback()
        user.balance = original_balance
        raise
    except Exception as exc:
        await db.rollback()
        user.balance = original_balance
        logger.exception(
            "Ошибка начисления бонусов (%s) user_id=%s",
            product_label,
            user.id,
        )
        raise ValueError(
            f"Не удалось начислить бонусы {product_label}. Пожалуйста, попробуйте позже."
        ) from exc
    else:
        logger.info(
            "%s бонусы начислены: user_id=%s, bonus=%s",
            product_label,
            user.id,
            bonus_amount,
        )

        try:
            admin_message = (
                f"🎁 <b>Покупка бонусов {escape_html(product_label)}!</b>\n\n"
                f"👤 <b>Пользователь:</b> {escape_html(user.first_name or '')} "
                f"(@{escape_html(user.username or str(user.telegram_id or user.id))})\n"
                f"📞 <b>Телефон:</b> {escape_html(user.phone_number or 'не указан')}\n"
                f"💼 <b>Должность:</b> {escape_html(user.position or '')}\n\n"
                f"💰 <b>Куплено бонусов:</b> {bonus_amount}\n"
                f"💸 <b>Потрачено спасибок:</b> {thanks_cost}\n"
                f"📉 <b>Новый баланс:</b> {user.balance} спасибок"
            )
            await safe_admin_notify(
                chat_id=settings.TELEGRAM_CHAT_ID,
                text=admin_message,
                message_thread_id=settings.TELEGRAM_PURCHASE_TOPIC_ID,
            )
        except Exception as e:
            logger.exception("Could not send bonus purchase admin notification: %s", e)

        try:
            from email_service import (
                send_purchase_confirmation_to_user,
                send_purchase_notification_to_admins,
            )

            user_name_display = f"{user.first_name or ''} {user.last_name or ''}".strip()
            item_name = f"Бонусы {product_label}"
            if user.email:
                await send_purchase_confirmation_to_user(
                    to_email=user.email,
                    user_name=user_name_display,
                    item_name=item_name,
                    amount=int(thanks_cost),
                    purchase_type="statix",
                )
            await send_purchase_notification_to_admins(
                purchase_type="statix",
                user_name=user_name_display,
                user_phone=user.phone_number or "",
                user_email=user.email,
                item_name=item_name,
                amount=int(thanks_cost),
                extra_info=f"Куплено бонусов: {bonus_amount}",
            )
        except Exception as e:
            print(f"Could not send bonus purchase emails. Error: {e}")

        await _create_notification(
            db,
            user.id,
            "purchase",
            f"Покупка бонусов {product_label}",
            f"Куплено {bonus_amount} бонусов за {thanks_cost} спасибок.",
        )
        await db.commit()

    return {
        "new_balance": user.balance,
        "purchased_bonus_amount": bonus_amount,
        "thanks_spent": thanks_cost,
    }

# --- НОВАЯ ФУНКЦИЯ ДЛЯ ТЕСТИРОВАНИЯ ---
# (Она почти идентична generate_monthly_leaderboard_banners,
# но использует period='current_month')

async def generate_current_month_test_banners(db: AsyncSession):
    """
    Создает баннеры для Топ-3 ТЕКУЩЕГО месяца (для тестирования).
    Удаляет старые баннеры (типа 'leaderboard_...'), чтобы заменить их.
    """
    
    # 1. Удаляем все старые баннеры рейтинга (чтобы не было дублей)
    await db.execute(
        delete(models.Banner).where(
            models.Banner.banner_type.in_(['leaderboard_receivers', 'leaderboard_senders'])
        )
    )
    
    # 2. Получаем Топ-3 Получателей (за ТЕКУЩИЙ месяц)
    try:
        top_receivers_data = await get_leaderboard_data(
            db, 
            period='current_month', # <-- ГЛАВНОЕ ИЗМЕНЕНИЕ
            leaderboard_type='received'
        )
        
        top_3_receivers = [
            _leaderboard_banner_user_payload(i, item)
            for i, item in enumerate(top_receivers_data[:3])
        ]

        if top_3_receivers:
            receivers_banner = models.Banner(
                banner_type='leaderboard_receivers',
                position='main', 
                is_active=True,
                link_url='/leaderboard', 
                data={"users": top_3_receivers}
            )
            db.add(receivers_banner)
            print("TEST banner for receivers CREATED.")
        else:
            print("No data for TEST receivers banner (current_month).")

    except Exception as e:
        print(f"Failed to generate 'receivers' test banner: {e}")

    # 5. Получаем Топ-3 Отправителей (за ТЕКУЩИЙ месяц)
    try:
        top_senders_data = await get_leaderboard_data(
            db, 
            period='current_month', # <-- ГЛАВНОЕ ИЗМЕНЕНИЕ
            leaderboard_type='sent'
        )
        
        top_3_senders = [
            _leaderboard_banner_user_payload(i, item)
            for i, item in enumerate(top_senders_data[:3])
        ]

        if top_3_senders:
            senders_banner = models.Banner(
                banner_type='leaderboard_senders',
                position='main',
                is_active=True,
                link_url='/leaderboard',
                data={"users": top_3_senders}
            )
            db.add(senders_banner)
            print("TEST banner for senders CREATED.")
        else:
            print("No data for TEST senders banner (current_month).")

    except Exception as e:
        print(f"Failed to generate 'senders' test banner: {e}")

    await db.commit()
    print("TEST leaderboard banners generation finished.")

# --- ФУНКЦИИ ДЛЯ СОВМЕСТНЫХ ПОДАРКОВ ---

async def create_shared_gift_invitation(db: AsyncSession, invitation: schemas.CreateSharedGiftInvitationRequest):
    """Создать приглашение на совместный подарок"""
    # Проверяем, что товар существует и является совместным подарком
    item_result = await db.execute(
        select(models.MarketItem).where(models.MarketItem.id == invitation.item_id)
    )
    item = item_result.scalar_one_or_none()
    
    if not item:
        raise ValueError("Товар не найден")
    
    if not item.is_shared_gift:
        raise ValueError("Товар не является совместным подарком")
    
    # Проверяем, что приглашаемый пользователь существует
    invited_user_result = await db.execute(
        select(models.User).where(models.User.id == invitation.invited_user_id)
    )
    invited_user = invited_user_result.scalar_one_or_none()
    
    if not invited_user:
        raise ValueError("Приглашаемый пользователь не найден")
    
    # Проверяем, что покупатель существует
    buyer_result = await db.execute(
        select(models.User).where(models.User.id == invitation.buyer_id)
    )
    buyer = buyer_result.scalar_one_or_none()
    
    if not buyer:
        raise ValueError("Покупатель не найден")
    
    # Проверяем, что у покупателя достаточно средств
    if buyer.balance < item.price:
        raise ValueError("Недостаточно средств для покупки")
    
    # Списываем полную стоимость товара с покупателя
    buyer.balance -= item.price
    
    # Создаем приглашение с истечением через 24 часа
    expires_at = datetime.utcnow() + timedelta(hours=24)
    
    db_invitation = models.SharedGiftInvitation(
        buyer_id=invitation.buyer_id,
        invited_user_id=invitation.invited_user_id,
        item_id=invitation.item_id,
        expires_at=expires_at
    )
    
    db.add(db_invitation)
    await db.commit()
    await db.refresh(db_invitation)
    
    # Отправляем уведомление приглашенному пользователю
    try:
        # Игнорируем анонимизированных пользователей (telegram_id < 0)
        if invited_user.telegram_id and invited_user.telegram_id >= 0:
            await send_telegram_message(
                invited_user.telegram_id,
                f"🎁 <b>Приглашение на совместный подарок!</b>\n\n"
                f"👤 <b>{escape_html(buyer.first_name or '')} {escape_html(buyer.last_name or '')}</b> приглашает вас разделить товар <b>{escape_html(item.name)}</b>\n\n"
                f"💰 Стоимость будет разделена 50/50\n"
                f"⏰ Приглашение действует 24 часа",
                {
                    "inline_keyboard": [
                        [
                            {
                                "text": "✅ Принять",
                                "callback_data": f"accept_shared_gift_{db_invitation.id}"
                            },
                            {
                                "text": "❌ Отказаться", 
                                "callback_data": f"reject_shared_gift_{db_invitation.id}"
                            }
                        ]
                    ]
                }
            )
    except Exception as e:
        print(f"Failed to send shared gift invitation notification: {e}")

    buyer_name = f"{buyer.first_name or ''} {buyer.last_name or ''}".strip()
    await _create_notification(
        db, invited_user.id, "shared_gift",
        "Приглашение на совместный подарок",
        f'{buyer_name} приглашает разделить товар "{item.name}".',
    )
    await db.commit()

    return db_invitation

async def get_shared_gift_invitation(db: AsyncSession, invitation_id: int):
    """Получить приглашение на совместный подарок"""
    result = await db.execute(
        select(models.SharedGiftInvitation)
        .where(models.SharedGiftInvitation.id == invitation_id)
        .options(
            selectinload(models.SharedGiftInvitation.buyer),
            selectinload(models.SharedGiftInvitation.invited_user),
            selectinload(models.SharedGiftInvitation.item)
        )
    )
    return result.scalar_one_or_none()

async def accept_shared_gift_invitation(db: AsyncSession, invitation_id: int, user_id: int):
    """Принять приглашение на совместный подарок"""
    invitation = await get_shared_gift_invitation(db, invitation_id)
    
    if not invitation:
        raise ValueError("Приглашение не найдено")
    
    if invitation.invited_user_id != user_id:
        raise ValueError("Вы не можете принять это приглашение")
    
    if invitation.status != 'pending':
        raise ValueError("Приглашение уже обработано")
    
    if datetime.utcnow() > invitation.expires_at:
        # Приглашение истекло, возвращаем деньги покупателю
        await refund_shared_gift_purchase(db, invitation)
        raise ValueError("Приглашение истекло, средства возвращены")
    
    # Получаем данные покупателя и товара
    buyer_result = await db.execute(
        select(models.User).where(models.User.id == invitation.buyer_id)
    )
    buyer = buyer_result.scalar_one_or_none()
    
    item_result = await db.execute(
        select(models.MarketItem).where(models.MarketItem.id == invitation.item_id)
    )
    item = item_result.scalar_one_or_none()
    
    if not buyer or not item:
        raise ValueError("Ошибка получения данных")
    
    # Покупатель уже заплатил полную стоимость, ничего не возвращаем
    # Деление стоимости убрано - покупатель платит полную стоимость
    
    # Создаем покупку только для покупателя
    purchase_buyer = models.Purchase(
        user_id=invitation.buyer_id,
        item_id=invitation.item_id,
        price_paid=item.price,
    )
    db.add(purchase_buyer)
    
    # Приглашенный пользователь не получает покупку, так как не платит
    
    # Обновляем статус приглашения
    invitation.status = 'accepted'
    invitation.accepted_at = datetime.utcnow()
    
    # Уменьшаем остаток товара
    item.stock -= 1
    
    await db.commit()
    
    # Отправляем уведомление покупателю
    try:
        # Игнорируем анонимизированных пользователей (telegram_id < 0)
        if buyer.telegram_id and buyer.telegram_id >= 0:
            await send_telegram_message(
                buyer.telegram_id,
                f"✅ <b>Приглашение принято!</b>\n\n"
                f"👤 <b>{escape_html(invitation.invited_user.first_name or '')} {escape_html(invitation.invited_user.last_name or '')}</b> согласился разделить товар <b>{escape_html(item.name)}</b>\n\n"
                f"💰 Вам возвращена половина стоимости товара"
            )
    except Exception as e:
        print(f"Failed to send shared gift accepted notification: {e}")
    
    # Отправляем уведомление в админ-чат о совместной покупке
    try:
        admin_message = (
            f"🎁 <b>Совместная покупка в магазине!</b>\n\n"
            f"👤 <b>Покупатель:</b> {escape_html(buyer.first_name or '')} {escape_html(buyer.last_name or '')} (@{escape_html(buyer.username or str(buyer.telegram_id))})\n"
            f"📞 <b>Телефон покупателя:</b> {escape_html(buyer.phone_number or 'не указан')}\n"
        )
        admin_message += (
            f"👥 <b>Приглашенный:</b> {escape_html(invitation.invited_user.first_name or '')} {escape_html(invitation.invited_user.last_name or '')} (@{escape_html(invitation.invited_user.username or str(invitation.invited_user.telegram_id))})\n"
            f"📞 <b>Телефон приглашенного:</b> {escape_html(invitation.invited_user.phone_number or 'не указан')}\n"
        )
        admin_message += (
            f"\n🎁 <b>Товар:</b> {escape_html(item.name)}\n"
            f"💰 <b>Стоимость:</b> {item.price} спасибок (оплачено покупателем)\n\n"
            f"📉 <b>Баланс покупателя:</b> {buyer.balance} спасибок"
        )
        
        await safe_admin_notify(
            chat_id=settings.TELEGRAM_CHAT_ID,
            text=admin_message,
            message_thread_id=settings.TELEGRAM_PURCHASE_TOPIC_ID,
        )
    except Exception as e:
        logger.exception("Failed to send shared gift admin notification: %s", e)

    # Email покупателю и админам
    try:
        from email_service import (
            send_purchase_confirmation_to_user,
            send_purchase_notification_to_admins,
        )
        buyer_name = f"{buyer.first_name or ''} {buyer.last_name or ''}".strip()
        invited_name = f"{invitation.invited_user.first_name or ''} {invitation.invited_user.last_name or ''}".strip()
        if buyer.email:
            await send_purchase_confirmation_to_user(
                to_email=buyer.email,
                user_name=buyer_name,
                item_name=item.name,
                amount=item.price,
                purchase_type="shared",
            )
        await send_purchase_notification_to_admins(
            purchase_type="shared",
            user_name=buyer_name,
            user_phone=buyer.phone_number or "",
            user_email=buyer.email,
            item_name=item.name,
            amount=item.price,
            extra_info=f"Приглашённый: {invited_name}. Совместная покупка завершена.",
        )
    except Exception as e:
        print(f"Could not send shared gift emails. Error: {e}")

    invited_name = f"{invitation.invited_user.first_name or ''} {invitation.invited_user.last_name or ''}".strip()
    await _create_notification(
        db, buyer.id, "shared_gift",
        "Приглашение принято",
        f'{invited_name} согласился разделить товар "{item.name}". Возвращена половина стоимости.',
    )
    await db.commit()

    return {
        "message": "Приглашение принято успешно",
        "new_balance": buyer.balance
    }

async def reject_shared_gift_invitation(db: AsyncSession, invitation_id: int, user_id: int):
    """Отклонить приглашение на совместный подарок"""
    invitation = await get_shared_gift_invitation(db, invitation_id)
    
    if not invitation:
        raise ValueError("Приглашение не найдено")
    
    if invitation.invited_user_id != user_id:
        raise ValueError("Вы не можете отклонить это приглашение")
    
    if invitation.status != 'pending':
        raise ValueError("Приглашение уже обработано")
    
    # Обновляем статус приглашения
    invitation.status = 'rejected'
    invitation.rejected_at = datetime.utcnow()
    
    # Возвращаем деньги покупателю
    await refund_shared_gift_purchase(db, invitation)
    
    await db.commit()
    
    # Отправляем уведомление покупателю
    try:
        buyer_result = await db.execute(
            select(models.User).where(models.User.id == invitation.buyer_id)
        )
        buyer = buyer_result.scalar_one_or_none()
        
        item_result = await db.execute(
            select(models.MarketItem).where(models.MarketItem.id == invitation.item_id)
        )
        item = item_result.scalar_one_or_none()
        
        if buyer and item:
            # Игнорируем анонимизированных пользователей (telegram_id < 0)
            if buyer.telegram_id and buyer.telegram_id >= 0:
                await send_telegram_message(
                    buyer.telegram_id,
                    f"❌ <b>Приглашение отклонено</b>\n\n"
                    f"👤 <b>{escape_html(invitation.invited_user.first_name or '')} {escape_html(invitation.invited_user.last_name or '')}</b> отклонил приглашение на товар <b>{escape_html(item.name)}</b>\n\n"
                    f"💰 Вам возвращена полная стоимость товара"
                )
    except Exception as e:
        print(f"Failed to send shared gift rejected notification: {e}")

    try:
        invited_name = f"{invitation.invited_user.first_name or ''} {invitation.invited_user.last_name or ''}".strip()
        item_name = item.name if item else "товар"
        await _create_notification(
            db, invitation.buyer_id, "shared_gift",
            "Приглашение отклонено",
            f'{invited_name} отклонил приглашение на товар "{item_name}". Возвращена полная стоимость.',
        )
        await db.commit()
    except Exception:
        pass

    return {
        "message": "Приглашение отклонено, средства возвращены"
    }

async def refund_shared_gift_purchase(db: AsyncSession, invitation: models.SharedGiftInvitation):
    """Возврат средств за совместный подарок"""
    buyer_result = await db.execute(
        select(models.User).where(models.User.id == invitation.buyer_id)
    )
    buyer = buyer_result.scalar_one_or_none()
    
    item_result = await db.execute(
        select(models.MarketItem).where(models.MarketItem.id == invitation.item_id)
    )
    item = item_result.scalar_one_or_none()
    
    if buyer and item:
        # Возвращаем полную стоимость товара (покупатель уже заплатил полную стоимость)
        buyer.balance += item.price

async def get_user_shared_gift_invitations(db: AsyncSession, user_id: int, status: str = None):
    """Получить приглашения пользователя на совместные подарки"""
    query = select(models.SharedGiftInvitation).where(
        or_(
            models.SharedGiftInvitation.buyer_id == user_id,
            models.SharedGiftInvitation.invited_user_id == user_id
        )
    )
    
    if status:
        query = query.where(models.SharedGiftInvitation.status == status)
    
    result = await db.execute(
        query.options(
            selectinload(models.SharedGiftInvitation.buyer),
            selectinload(models.SharedGiftInvitation.invited_user),
            selectinload(models.SharedGiftInvitation.item)
        )
    )
    return result.scalars().all()

async def cleanup_expired_shared_gift_invitations(db: AsyncSession):
    """Очистка истекших приглашений на совместные подарки"""
    now = datetime.utcnow()
    
    # Находим истекшие приглашения
    expired_invitations_result = await db.execute(
        select(models.SharedGiftInvitation).where(
            models.SharedGiftInvitation.status == 'pending',
            models.SharedGiftInvitation.expires_at < now
        )
    )
    expired_invitations = expired_invitations_result.scalars().all()
    
    # Возвращаем деньги за каждое истекшее приглашение
    for invitation in expired_invitations:
        await refund_shared_gift_purchase(db, invitation)
        invitation.status = 'expired'
        
        # Отправляем уведомление покупателю
        try:
            buyer_result = await db.execute(
                select(models.User).where(models.User.id == invitation.buyer_id)
            )
            buyer = buyer_result.scalar_one_or_none()
            
            item_result = await db.execute(
                select(models.MarketItem).where(models.MarketItem.id == invitation.item_id)
            )
            item = item_result.scalar_one_or_none()
            
            if buyer and item:
                # Игнорируем анонимизированных пользователей (telegram_id = -1)
                if buyer.telegram_id and buyer.telegram_id != -1:
                    await send_telegram_message(
                        buyer.telegram_id,
                        f"⏰ <b>Приглашение истекло</b>\n\n"
                        f"Время на принятие приглашения на товар <b>{escape_html(item.name)}</b> истекло\n\n"
                        f"💰 Вам возвращена полная стоимость товара"
                    )
        except Exception as e:
            print(f"Failed to send shared gift expired notification: {e}")

        if item:
            await _create_notification(
                db, invitation.buyer_id, "shared_gift",
                "Приглашение истекло",
                f'Время на принятие приглашения на товар "{item.name}" истекло. Возвращена полная стоимость.',
            )
    
    await db.commit()
    return len(expired_invitations)
