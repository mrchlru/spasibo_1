from sqlalchemy import Column, Integer, String, ForeignKey, DateTime, BigInteger, Boolean, Date, Text, func, UniqueConstraint
from sqlalchemy.orm import declarative_base, relationship
from sqlalchemy.dialects.postgresql import JSON, BYTEA
from sqlalchemy.orm import relationship, Mapped, mapped_column
from database import Base
from datetime import date, datetime
from typing import Optional

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    telegram_id = Column(BigInteger, nullable=True)
    first_name = Column(String, nullable=True)
    last_name = Column(String, nullable=False)
    status = Column(String, default='pending', nullable=False)
    position = Column(String, nullable=False)
    department = Column(String, nullable=False)
    username = Column(String, nullable=True)
    telegram_photo_url = Column(String, nullable=True)
    phone_number = Column(String, nullable=False)
    date_of_birth = Column(Date, nullable=True)
    last_birthday_bonus_date = Column(Date, nullable=True)
    email = Column(String, nullable=True)  # Email пользователя для рассылок и уведомлений
    balance = Column(Integer, default=0)
    reserved_balance = Column(Integer, default=0)
    is_admin = Column(Boolean, default=False, nullable=False)
    daily_transfer_count = Column(Integer, default=0)
    daily_transfer_count_for_date = Column(Date, nullable=True)
    last_login_date: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    ticket_parts = Column(Integer, default=0)
    tickets = Column(Integer, default=0)
    last_ticket_part_reset = Column(Date, default=datetime.utcnow)
    last_ticket_reset = Column(Date, default=datetime.utcnow)
    card_barcode = Column(String, nullable=True) # Поле для хранения данных штрих-кода
    card_balance = Column(String, nullable=True) # Поле для хранения баланса карты
    registration_date = Column(DateTime, default=func.now())
    
    # Поля для аутентификации через браузер
    # Поля login и password_hash могут быть NULL, так как не все пользователи используют вход через браузер
    login = Column(String(255), nullable=True, unique=True) # Уникальный логин для входа в браузере (может быть NULL)
    password_hash = Column(String(255), nullable=True) # Хеш пароля для входа в браузере (может быть NULL)
    password_plain = Column(String(255), nullable=True) # Пароль в открытом виде (только для админов, может быть NULL)
    browser_auth_enabled = Column(Boolean, default=False, nullable=False) # Флаг, что пользователь может входить через браузер
    can_publish_feed_posts = Column(Boolean, default=False, server_default='false', nullable=False)
    avatar_storage_key = Column(String(512), nullable=True)
    avatar_updated_at = Column(DateTime, nullable=True)
    avatar_webp: Mapped[Optional[bytes]] = mapped_column(BYTEA, nullable=True)

    has_seen_onboarding: Mapped[bool] = mapped_column(Boolean, default=False, server_default='false', nullable=False)
    has_interacted_with_bot: Mapped[bool] = mapped_column(Boolean, default=False, server_default='false', nullable=False)
    last_client_platform: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    last_client_shell: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    has_ios_pwa: Mapped[bool] = mapped_column(Boolean, default=False, server_default='false', nullable=False)
    has_android_app: Mapped[bool] = mapped_column(Boolean, default=False, server_default='false', nullable=False)
    fair_play_strike_count: Mapped[int] = mapped_column(Integer, default=0, server_default='0', nullable=False)
    fair_play_last_violation_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    fair_play_ban_until: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    fair_play_limit_mode: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    fair_play_limit_cap: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    fair_play_limit_until: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    fair_play_suspicious_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    fair_play_weekly_sent_count: Mapped[int] = mapped_column(Integer, default=0, server_default='0', nullable=False)
    fair_play_weekly_sent_for_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    referral_code: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    referred_by_code: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    sent_transactions = relationship(
        "Transaction",
        back_populates="sender",
        foreign_keys="Transaction.sender_id",
        cascade="all, delete-orphan",
        passive_deletes=True
    )
    received_transactions = relationship(
        "Transaction",
        back_populates="receiver",
        foreign_keys="Transaction.receiver_id",
        cascade="all, delete-orphan",
        passive_deletes=True
    )
    purchases = relationship("Purchase", back_populates="user")
    market_item_favorites = relationship(
        "MarketItemFavorite",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    pending_updates = relationship("PendingUpdate", back_populates="user")

    sessions = relationship("UserSession", back_populates="user", cascade="all, delete-orphan", passive_deletes=True)

class UserSession(Base):
    __tablename__ = 'user_sessions'

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete="CASCADE"))

    session_start: Mapped[datetime] = mapped_column(DateTime, default=func.now())
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=func.now(), onupdate=func.now())
    client_platform: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    client_shell: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)

    user = relationship("User", back_populates="sessions")
    
class Transaction(Base):
    __tablename__ = "transactions"
    id = Column(Integer, primary_key=True, index=True)
    sender_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    receiver_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    amount = Column(Integer, nullable=False)
    message = Column(String, nullable=True)
    timestamp = Column(DateTime, default=datetime.utcnow)
    sender = relationship("User", back_populates="sent_transactions", foreign_keys=[sender_id], lazy='selectin')
    receiver = relationship("User", back_populates="received_transactions", foreign_keys=[receiver_id], lazy='selectin')

class MarketItem(Base):
    __tablename__ = "market_items"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    description = Column(String, nullable=True)
    price = Column(Integer, nullable=False)
    price_rub = Column(Integer, nullable=False) 
    stock = Column(Integer, default=0)
    original_price: Mapped[Optional[int]]
    image_url = Column(String, nullable=True)
    is_archived = Column(Boolean, default=False, nullable=False)
    archived_at = Column(DateTime, nullable=True)
    is_auto_issuance: Mapped[bool] = mapped_column(default=False)
    is_shared_gift: Mapped[bool] = mapped_column(default=False)
    is_local_purchase: Mapped[bool] = mapped_column(default=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    prize_folder_slug: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    purchases = relationship("Purchase", back_populates="item")
    codes = relationship("ItemCode", back_populates="market_item", cascade="all, delete-orphan")
    favorites = relationship(
        "MarketItemFavorite",
        back_populates="market_item",
        cascade="all, delete-orphan",
    )

class MarketItemFavorite(Base):
    __tablename__ = "market_item_favorites"
    __table_args__ = (
        UniqueConstraint("user_id", "market_item_id", name="uq_market_item_favorites_user_item"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    market_item_id: Mapped[int] = mapped_column(
        ForeignKey("market_items.id", ondelete="CASCADE"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now())

    user = relationship("User", back_populates="market_item_favorites")
    market_item = relationship("MarketItem", back_populates="favorites")

class Purchase(Base):
    __tablename__ = "purchases"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    item_id = Column(Integer, ForeignKey("market_items.id"), nullable=False)
    timestamp = Column(DateTime, default=datetime.utcnow)
    price_paid: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    user = relationship("User", back_populates="purchases")
    item = relationship("MarketItem", back_populates="purchases")

class ItemCode(Base):
    __tablename__ = 'item_codes'

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    code_value: Mapped[str] = mapped_column(unique=True, index=True)
    is_issued: Mapped[bool] = mapped_column(default=False)

    market_item_id: Mapped[int] = mapped_column(ForeignKey('market_items.id', ondelete="CASCADE"))
    issued_to_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey('users.id', ondelete="SET NULL"))
    purchase_id: Mapped[Optional[int]] = mapped_column(ForeignKey('purchases.id', ondelete="SET NULL"))
    
    market_item = relationship("MarketItem", back_populates="codes")
    issued_to_user = relationship("User")

class Banner(Base):
    __tablename__ = "banners"
    id = Column(Integer, primary_key=True, index=True)
    image_url = Column(String, nullable=True)
    link_url = Column(String, nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    position = Column(String, default='feed', nullable=False)
    banner_type: Mapped[str] = mapped_column(String(50), default='image', server_default='image', nullable=False)
    data: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

class RouletteWin(Base):
    __tablename__ = "roulette_wins"
    id = Column(Integer, primary_key=True, index=True)
    amount = Column(Integer, nullable=False)
    timestamp = Column(DateTime, default=datetime.utcnow)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    user = relationship("User", lazy='selectin')

class PendingUpdate(Base):
    __tablename__ = "pending_updates"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    old_data = Column(JSON, nullable=False)
    new_data = Column(JSON, nullable=False)
    status = Column(String, default='pending', nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    
    user = relationship("User", back_populates="pending_updates")

class StatixBonusItem(Base):
    __tablename__ = "statix_bonus_items"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, server_default="Бонусы Teams Bonus", default="Бонусы Teams Bonus", nullable=False)
    description = Column(String, nullable=True)
    image_url = Column(String, nullable=True)
    is_active = Column(Boolean, server_default="true", default=True, nullable=False)
    thanks_to_statix_rate = Column(Integer, server_default="10", default=10, nullable=False)
    min_bonus_per_step = Column(Integer, server_default="100", default=100, nullable=False)
    max_bonus_per_step = Column(Integer, server_default="10000", default=10000, nullable=False)
    bonus_step = Column(Integer, server_default="100", default=100, nullable=False)
    created_at = Column(DateTime, server_default=func.now(), default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), default=func.now(), onupdate=func.now())

class SharedGiftInvitation(Base):
    __tablename__ = "shared_gift_invitations"
    id = Column(Integer, primary_key=True, index=True)
    buyer_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    invited_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    item_id = Column(Integer, ForeignKey("market_items.id"), nullable=False)
    status = Column(String, default='pending', nullable=False)
    created_at = Column(DateTime, default=func.now())
    expires_at = Column(DateTime, nullable=False)
    accepted_at = Column(DateTime, nullable=True)
    rejected_at = Column(DateTime, nullable=True)
    
    buyer = relationship("User", foreign_keys=[buyer_id], lazy='selectin')
    invited_user = relationship("User", foreign_keys=[invited_user_id], lazy='selectin')
    item = relationship("MarketItem", lazy='selectin')

class LocalGift(Base):
    __tablename__ = "local_purchases"  # Оставляем старое название таблицы для совместимости
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    item_id = Column(Integer, ForeignKey("market_items.id"), nullable=False)
    purchase_id = Column(Integer, ForeignKey("purchases.id"), nullable=False)
    city = Column(String, nullable=False)
    website_url = Column(String, nullable=False)
    status = Column(String, default='pending', nullable=False)
    reserved_amount = Column(Integer, nullable=False)
    created_at = Column(DateTime, default=func.now())
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now())
    
    user = relationship("User", lazy='selectin')
    item = relationship("MarketItem", lazy='selectin')
    purchase = relationship("Purchase", lazy='selectin')

class Notification(Base):
    __tablename__ = "notifications"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    type = Column(String(50), nullable=False)
    title = Column(String(255), nullable=False)
    message = Column(String, nullable=False)
    is_read = Column(Boolean, default=False, server_default="false", nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)

    user = relationship("User")

class PushSubscription(Base):
    __tablename__ = "push_subscriptions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    endpoint = Column(String, unique=True, nullable=False, index=True)
    p256dh = Column(String, nullable=False)
    auth = Column(String, nullable=False)
    user_agent = Column(String, nullable=True)
    is_active = Column(Boolean, default=True, server_default="true", nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    last_used_at = Column(DateTime, nullable=True)

    user = relationship("User")

class AndroidFcmToken(Base):
    __tablename__ = "android_fcm_tokens"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token = Column(String, unique=True, nullable=False, index=True)
    device_name = Column(String(128), nullable=True)
    is_active = Column(Boolean, default=True, server_default="true", nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    last_used_at = Column(DateTime, nullable=True)

    user = relationship("User")

class FeedPost(Base):
    """Новость в объединённой ленте приложения."""

    __tablename__ = "feed_posts"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(255), nullable=False)
    body = Column(Text, nullable=True)
    is_pinned = Column(Boolean, default=False, server_default="false", nullable=False)
    pin_order = Column(Integer, default=0, server_default="0", nullable=False)
    is_published = Column(Boolean, default=True, server_default="true", nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    audience: Mapped[str] = mapped_column(
        String(32), default="all", server_default="all", nullable=False
    )
    created_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    published_at = Column(DateTime, server_default=func.now(), nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)

    attachments = relationship(
        "FeedPostAttachment",
        back_populates="post",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    created_by = relationship("User", foreign_keys=[created_by_user_id])


class FeedPostAttachment(Base):
    """Вложение к новости ленты."""

    __tablename__ = "feed_post_attachments"

    id = Column(Integer, primary_key=True, index=True)
    feed_post_id = Column(Integer, ForeignKey("feed_posts.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(16), nullable=False)
    url = Column(String(1024), nullable=False)
    filename = Column(String(512), nullable=True)
    content_type = Column(String(128), nullable=True)
    sort_order = Column(Integer, default=0, server_default="0", nullable=False)

    post = relationship("FeedPost", back_populates="attachments")


class FeedPostView(Base):
    """Уникальный просмотр новости пользователем."""

    __tablename__ = "feed_post_views"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    feed_post_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("feed_posts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    viewed_at: Mapped[datetime] = mapped_column(DateTime, default=func.now(), nullable=False)

    __table_args__ = (UniqueConstraint("feed_post_id", "user_id", name="uq_feed_post_view_user"),)


class FeedPostReaction(Base):
    """Одна реакция пользователя на новость (emoji из фиксированного набора)."""

    __tablename__ = "feed_post_reactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    feed_post_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("feed_posts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    emoji: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now(), nullable=False)

    __table_args__ = (UniqueConstraint("feed_post_id", "user_id", name="uq_feed_post_reaction_user"),)


class FairPlayReceiverEvent(Base):
    """Зафиксированное нарушение «карусели» у получателя за календарный день МСК."""

    __tablename__ = "fair_play_receiver_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    receiver_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    trigger_date: Mapped[date] = mapped_column(Date, nullable=False)
    distinct_sender_count: Mapped[int] = mapped_column(Integer, nullable=False)
    processed_at: Mapped[datetime] = mapped_column(DateTime, default=func.now(), nullable=False)

    __table_args__ = (UniqueConstraint("receiver_id", "trigger_date", name="uq_fair_play_receiver_day"),)


class FairPlayAuditLog(Base):
    """Журнал fair-play событий и действий админа."""

    __tablename__ = "fair_play_audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    related_user_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    details: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now(), nullable=False)


class AppSettings(Base):
    __tablename__ = "app_settings"

    id = Column(Integer, primary_key=True, index=True)
    season_theme = Column(String, default="summer", nullable=False)
    updated_at = Column(DateTime, default=func.now(), onupdate=func.now(), nullable=False)
    # URL картинок интерфейса (лето/зима), JSON: { "summer": {...}, "winter": {...} }
    theme_assets = Column(JSON, nullable=True)
    # Релиз Android APK для промпта установки в браузере
    android_release = Column(JSON, nullable=True)
    # Мягкая реклама установки (ПК QR / iOS Home Screen / Android браузер)
    install_promo = Column(JSON, nullable=True)
    # Реферальная кампания (бонусы, сроки, аудитория рекламы)
    referral = Column(JSON, nullable=True)
    # Fair Play: {"enabled": true/false}
    fair_play = Column(JSON, nullable=True)


class InstallPromoUserState(Base):
    """Snooze / done рекламы установки на аккаунт (общее для всех устройств)."""

    __tablename__ = "install_promo_user_states"

    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    snoozed_until: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    done_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    done_reason: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=func.now(), onupdate=func.now(), nullable=False)


class ReferralAttribution(Base):
    """Приглашение по реферальной ссылке в рамках кампании."""

    __tablename__ = "referral_attributions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    campaign_key: Mapped[str] = mapped_column(String(64), nullable=False)
    inviter_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    invitee_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    attributed_at: Mapped[datetime] = mapped_column(DateTime, default=func.now(), nullable=False)
    send_days = Column(JSON, nullable=False, default=list)
    rewarded_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    inviter_bonus: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    invitee_bonus: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    referral_code_used: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)


class ReferralPromoUserState(Base):
    """Snooze / done рекламы реферальной акции на аккаунт."""

    __tablename__ = "referral_promo_user_states"

    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    snoozed_until: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    done_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    done_reason: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=func.now(), onupdate=func.now(), nullable=False)


class PasswordRecoveryChallenge(Base):
    """Одноразовый токен/код для восстановления пароля при повторной регистрации."""

    __tablename__ = "password_recovery_challenges"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    token: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    code_hash: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    consumed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=func.now(), nullable=False)


class NyEventSettings(Base):
    """Глобальные настройки новогоднего ивента (одна рабочая запись)."""

    __tablename__ = "ny_event_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    starts_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    ends_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    taps_required: Mapped[int] = mapped_column(Integer, default=7, server_default="7", nullable=False)
    photo_moderation_required: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    low_stock_threshold: Mapped[int] = mapped_column(Integer, default=20, server_default="20", nullable=False)
    force_ended: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), default=func.now(), onupdate=func.now(), nullable=False
    )


class NyCertificateBatch(Base):
    """Пакет загрузки сертификатов в админке."""

    __tablename__ = "ny_certificate_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_by: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    files_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class NyCertificate(Base):
    """Подарочный сертификат (картинка + ссылка)."""

    __tablename__ = "ny_certificates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    batch_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("ny_certificate_batches.id", ondelete="SET NULL"), nullable=True, index=True
    )
    image_key: Mapped[str] = mapped_column(String(512), nullable=False)
    thumb_key: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    link_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    content_type: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    original_filename: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    nominal: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="available", server_default="available", nullable=False)
    issued_to_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    issued_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    image_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    created_by: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    issued_to_user = relationship("User", foreign_keys=[issued_to_user_id], lazy="selectin")


class NyParticipant(Base):
    """Участник ивента: выданный сертификат (фото опционально, устаревшее)."""

    __tablename__ = "ny_participants"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    photo_key: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    photo_thumb_key: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    photo_status: Mapped[str] = mapped_column(
        String(20), default="none", server_default="none", nullable=False
    )
    photo_uploaded_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    gift_opened_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    certificate_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("ny_certificates.id", ondelete="SET NULL"), nullable=True, unique=True
    )

    user = relationship("User", lazy="selectin")
    certificate = relationship("NyCertificate", lazy="selectin")


class NyEventEligibleUser(Base):
    """Белый список сотрудников, которым доступен новогодний ивент."""

    __tablename__ = "ny_event_eligible_users"

    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), default=func.now(), nullable=False
    )

    user = relationship("User", lazy="selectin")


class NyEventLog(Base):
    """Аудит и статистика действий в новогоднем ивенте."""

    __tablename__ = "ny_event_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    event_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    payload: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
