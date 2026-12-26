from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator, model_validator
from typing import Optional, List, Literal
from datetime import datetime, date

class OrmBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

class MarketItemBase(OrmBase):
    id: int
    name: str
    description: Optional[str]
    price: int
    stock: int
    original_price: Optional[int] = None

class FairPlayStatus(BaseModel):
    """Статус fair play для UI (отправка/получение спасибок)."""

    is_fair_play_banned: bool = False
    ban_until: Optional[datetime] = None
    ban_reason: Optional[str] = None
    limit_mode: Optional[str] = None
    limit_cap: Optional[int] = None
    limit_until: Optional[datetime] = None
    limit_reason: Optional[str] = None
    suspicious_active: bool = False
    suspicious_at: Optional[datetime] = None
    strike_count: int = 0
    strike_reset_at: Optional[datetime] = None
    effective_daily_limit: int = 3


class UserBase(OrmBase):
    id: int
    telegram_id: Optional[int] = None
    position: str
    first_name: Optional[str] = None
    last_name: str
    department: str
    username: Optional[str] = None
    telegram_photo_url: Optional[str] = None


class PublicUserBrief(OrmBase):
    """Публичный профиль для ленты/рейтинга: без PII (email, телефон, telegram_id, login)."""

    id: int
    first_name: Optional[str] = None
    last_name: str
    position: str
    department: str
    username: Optional[str] = None
    telegram_photo_url: Optional[str] = None

class PurchaseForUserResponse(OrmBase):
    id: int
    timestamp: datetime
    item: MarketItemBase


class MyPurchaseItemResponse(BaseModel):
    """Покупка пользователя для блока «Купленные товары» в профиле."""

    id: int
    purchased_at: datetime
    item_id: int
    item_name: str
    image_url: Optional[str] = None
    price: int
    is_auto_issuance: bool = False
    issued_code: Optional[str] = None
    delivery_instructions: Optional[str] = None

class PurchaseForMarketResponse(OrmBase):
    id: int
    timestamp: datetime
    user: UserBase

class UserResponse(UserBase):
    balance: int
    reserved_balance: int = 0
    daily_transfer_count: int
    is_admin: bool
    status: Optional[str] = 'approved' 
    telegram_photo_url: Optional[str] = None
    ticket_parts: int
    tickets: int
    card_barcode: Optional[str] = None
    card_balance: Optional[str] = None
    phone_number: Optional[str] = None
    date_of_birth: Optional[date] = None
    email: Optional[str] = None
    has_seen_onboarding: bool
    has_interacted_with_bot: bool
    login: Optional[str] = None
    browser_auth_enabled: bool = False
    can_publish_feed_posts: bool = False
    registration_date: Optional[datetime] = None
    is_primary_admin: bool = False
    can_grant_admin: bool = False
    fair_play: Optional[FairPlayStatus] = None

    @field_serializer('date_of_birth')
    def serialize_date(self, dob: Optional[date], _info):
        if dob is None:
            return None
        return dob.isoformat()

    @field_serializer('registration_date')
    def serialize_registration_date(self, val: Optional[datetime], _info):
        if val is None:
            return None
        return val.isoformat()


class AdminUserResponse(UserResponse):
    """Профиль для админ-панели: может включать password_plain."""

    password_plain: Optional[str] = None


def public_user_brief(user: object) -> PublicUserBrief:
    """Краткий публичный профиль без PII для ленты и рейтинга."""
    from avatar_service import resolve_public_avatar_url

    brief = PublicUserBrief.model_validate(user)
    avatar_url = resolve_public_avatar_url(user)
    if avatar_url:
        return brief.model_copy(update={"telegram_photo_url": avatar_url})
    return brief


def user_response_for_public_api(user: object, *, fair_play_full: bool = False) -> UserResponse:
    """Ответ клиенту без password_plain; у веб-заявки в pending скрывает login."""
    from admin_utils import user_can_grant_admin, user_is_primary_admin
    from avatar_service import resolve_public_avatar_url
    import fair_play_service

    u = UserResponse.model_validate(user)
    avatar_url = resolve_public_avatar_url(user)
    fp_data = (
        fair_play_service.build_fair_play_status(user)
        if fair_play_full
        else {**fair_play_service.build_fair_play_public_hint(user), "effective_daily_limit": 3}
    )
    extra: dict = {
        "is_primary_admin": user_is_primary_admin(user),
        "can_grant_admin": user_can_grant_admin(user),
        "fair_play": FairPlayStatus(**fp_data),
    }
    if avatar_url:
        extra["telegram_photo_url"] = avatar_url
    tg = u.telegram_id
    is_web_pending = (u.status or "") == "pending" and (tg is None or tg < 0)
    if is_web_pending:
        extra["login"] = None
    return u.model_copy(update=extra)


def admin_user_response(user: object) -> AdminUserResponse:
    """Полный профиль для админ-панели, включая password_plain при наличии."""
    base = user_response_for_public_api(user)
    plain = getattr(user, "password_plain", None)
    return AdminUserResponse(**base.model_dump(), password_plain=plain)


def panel_admin_user_response(email: str) -> UserResponse:
    """Профиль для входа в админку по ADMIN_EMAILS + ADMIN_PANEL_PASSWORD (не строка в БД)."""
    normalized = email.strip().lower()
    return UserResponse(
        id=-1,
        telegram_id=None,
        position="—",
        first_name="Администратор",
        last_name="панели",
        department="—",
        username=None,
        balance=0,
        reserved_balance=0,
        daily_transfer_count=0,
        is_admin=True,
        status="approved",
        ticket_parts=0,
        tickets=0,
        card_barcode=None,
        card_balance=None,
        phone_number=None,
        date_of_birth=None,
        email=normalized or None,
        has_seen_onboarding=True,
        has_interacted_with_bot=False,
        login=None,
        browser_auth_enabled=False,
        can_publish_feed_posts=True,
        registration_date=None,
        is_primary_admin=True,
        can_grant_admin=True,
    )


class AdminPanelLoginRequest(BaseModel):
    """Тело POST /admin/auth/login."""

    email: str = Field(..., min_length=3)
    password: str = Field(..., min_length=1)


class AdminPanelLoginResponse(BaseModel):
    """Ответ после успешного входа в админ-панель по паролю."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserResponse


class AdminPanelMeResponse(BaseModel):
    """Текущий админ-панельный пользователь по Bearer-токену."""

    user: UserResponse


class ItemCodeResponse(OrmBase):
    id: int
    code_value: str
    is_issued: bool


class ItemCodesDeleteRequest(BaseModel):
    """Список id кодов/сертификатов для удаления у товара."""

    code_ids: List[int] = Field(..., min_length=1)


class MarketItemResponse(OrmBase):
    id: int
    name: str
    description: Optional[str]
    price: int
    stock: int
    price_rub: int
    image_url: Optional[str] = None
    is_archived: bool
    original_price: Optional[int] = None
    is_auto_issuance: bool
    is_shared_gift: bool
    is_local_purchase: bool
    sort_order: int = 0
    codes: List[ItemCodeResponse] = []


class MarketItemPublic(OrmBase):
    """Облегчённая схема товара для публичного списка (без выгрузки кодов).

    Кодами оперирует только админ-панель. Список кодов на каждой карточке товара
    в /market/items раздувал JSON в десятки раз и тормозил вкладку «Магазин».
    """

    id: int
    name: str
    description: Optional[str]
    price: int
    stock: int
    price_rub: int
    image_url: Optional[str] = None
    is_archived: bool
    original_price: Optional[int] = None
    is_auto_issuance: bool
    is_shared_gift: bool
    is_local_purchase: bool

class LoginRequest(BaseModel):
    login: str  # Логин для входа
    password: str

class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str

class RegisterRequest(BaseModel):
    telegram_id: Optional[str] = None
    first_name: str
    last_name: str
    position: str
    department: str
    username: Optional[str] = None
    telegram_photo_url: Optional[str] = None
    phone_number: str
    date_of_birth: Optional[str] = None
    email: Optional[str] = None
    referral_code: Optional[str] = None


class ExistingAccountMatchResponse(BaseModel):
    """Найден существующий аккаунт при попытке повторной регистрации."""

    code: str = "existing_account_match"
    recovery_token: str
    has_email: bool
    email: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    message: str


class AccountRecoverySendCodeRequest(BaseModel):
    """Запрос кода восстановления на email аккаунта."""

    recovery_token: str


class AccountRecoverySendCodeResponse(BaseModel):
    """Результат отправки кода восстановления."""

    ok: bool
    message: str
    email: Optional[str] = None


class AccountRecoveryConfirmRequest(BaseModel):
    """Подтверждение кода и установка нового пароля."""

    recovery_token: str
    code: str
    new_password: str


class AccountRecoveryConfirmResponse(BaseModel):
    """Результат смены пароля через восстановление."""

    ok: bool
    message: str
    login: Optional[str] = None
    email: Optional[str] = None

class FeedItem(OrmBase):
    id: int
    amount: int
    message: Optional[str]
    timestamp: datetime
    sender: PublicUserBrief
    receiver: PublicUserBrief

class LeaderboardItem(OrmBase):
    user: PublicUserBrief
    total_received: int

class TransferRequest(BaseModel):
    sender_id: int
    receiver_id: int
    message: Optional[str] = None

class PurchaseRequest(BaseModel):
    item_id: int
    # Устарело: покупатель берётся из авторизации, поле игнорируется.
    user_id: Optional[int] = None

class LocalGiftRequest(BaseModel):
    item_id: int
    city: str
    website_url: str
    # Устарело: покупатель берётся из авторизации, поле игнорируется.
    user_id: Optional[int] = None
    
class PurchaseResponse(BaseModel):
    message: str
    new_balance: int
    issued_code: Optional[str] = None
    reserved_balance: Optional[int] = None
    
class MarketItemCreate(BaseModel):
    name: str
    description: Optional[str] = Field(None, max_length=300)
    price_rub: int
    stock: int
    image_url: Optional[str] = None
    original_price: Optional[int] = None
    is_auto_issuance: bool = False
    is_shared_gift: bool = False
    is_local_purchase: bool = False
    codes_text: Optional[str] = None
    item_codes: Optional[List[str]] = []

class MarketItemUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = Field(None, max_length=300)
    price_rub: Optional[int] = None
    stock: Optional[int] = None
    image_url: Optional[str] = None
    original_price: Optional[int] = None
    is_auto_issuance: Optional[bool] = None
    is_shared_gift: Optional[bool] = None
    is_local_purchase: Optional[bool] = None
    added_stock: Optional[int] = None
    new_item_codes: Optional[List[str]] = []

class UserUpdate(BaseModel):
    last_name: Optional[str] = None
    department: Optional[str] = None
    position: Optional[str] = None
    phone_number: Optional[str] = None
    email: Optional[str] = None

class ProfileUpdateRequest(BaseModel):
    last_name: Optional[str] = None
    department: Optional[str] = None
    position: Optional[str] = None
    phone_number: Optional[str] = None
    email: Optional[str] = None

class AdminUserUpdate(BaseModel):
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    department: Optional[str] = None
    position: Optional[str] = None
    phone_number: Optional[str] = None
    date_of_birth: Optional[str] = None
    balance: Optional[int] = None
    tickets: Optional[int] = None
    ticket_parts: Optional[int] = None
    status: Optional[str] = None
    is_admin: Optional[bool] = None
    login: Optional[str] = None
    email: Optional[str] = None
    password: Optional[str] = None
    browser_auth_enabled: Optional[bool] = None
    can_publish_feed_posts: Optional[bool] = None
    teams_bonus_card: Optional[str] = None

class BannerBase(OrmBase):
    image_url: Optional[str] = None
    link_url: Optional[str] = None
    is_active: bool
    position: str
    banner_type: str = 'image'
    data: Optional[dict] = None

class BannerCreate(BannerBase):
    pass

class BannerUpdate(BaseModel):
    image_url: Optional[str] = None
    link_url: Optional[str] = None
    is_active: Optional[bool] = None
    position: Optional[str] = None
    banner_type: Optional[str] = None
    data: Optional[dict] = None

class BannerResponse(BannerBase):
    id: int
    image_url: Optional[str]
    
    class Config:
        from_attributes = True

class RouletteWinResponse(OrmBase):
    id: int
    amount: int
    timestamp: datetime
    user: PublicUserBrief

class SpinResponse(BaseModel):
    prize_won: int
    new_balance: int
    new_tickets: int

class MyRankResponse(BaseModel):
    rank: Optional[int]
    total_received: int
    total_participants: int

class GeneralStatsResponse(BaseModel):
    new_users_count: int
    transactions_count: int
    active_users_count: int
    total_turnover: int
    store_purchases_count: int
    total_store_spent: int


class DashboardTopStoreItem(BaseModel):
    name: str
    purchase_count: int


class DashboardActivityPeriod(BaseModel):
    period_days: int
    period_label: str
    active_users: int
    inactive_users: int
    active_percent: float
    week_change_percent: Optional[float] = None


class DashboardStatsResponse(BaseModel):
    total_users: int
    active_users_count: int
    transactions_count: int
    total_balance: int
    store_purchases_count: int
    total_store_spent: int
    top_store_items: List[DashboardTopStoreItem]
    activity_by_period: List[DashboardActivityPeriod]
    fair_play_banned_count: int = 0
    fair_play_limited_count: int = 0
    fair_play_suspicious_count: int = 0


class FairPlayAdminUser(BaseModel):
    """Пользователь с fair-play санкциями для админки."""

    user: UserResponse
    fair_play: FairPlayStatus

class HourlyActivityStats(BaseModel):
    hourly_stats: dict[int, int]

class UserEngagement(OrmBase):
    user: UserResponse
    count: int

class UserEngagementStats(BaseModel):
    top_senders: List['UserEngagement']
    top_receivers: List['UserEngagement']
    
class PopularItem(OrmBase):
    item: MarketItemResponse
    purchase_count: int
    
class PopularItemsStats(BaseModel):
    items: List['PopularItem']


class FavoriteItem(OrmBase):
    item: MarketItemResponse
    favorite_count: int


class FavoriteItemsStats(BaseModel):
    items: List['FavoriteItem']


class MarketFavoriteIdsResponse(BaseModel):
    item_ids: List[int]

class InactiveUsersStats(BaseModel):
    users: List[UserResponse]

class ThemeSeasonAssets(BaseModel):
    """URL изображений для одной сезонной темы (пустые поля — дефолты из фронта)."""

    header_image_mobile: Optional[str] = None
    header_image_desktop: Optional[str] = None
    section_header_image: Optional[str] = None
    page_header_logo: Optional[str] = None
    page_header_divider: Optional[str] = None
    section_slider_knob: Optional[str] = None
    sidenav_logo: Optional[str] = None
    thanks_button: Optional[str] = None
    thanks_feed_logo: Optional[str] = None
    leaderboard_thanks_logo: Optional[str] = None


class ThemeAssetsPayload(BaseModel):
    summer: Optional[ThemeSeasonAssets] = None
    winter: Optional[ThemeSeasonAssets] = None


class AndroidReleasePayload(BaseModel):
    """Публичные настройки релиза Android APK."""

    enabled: bool = False
    version_code: int = Field(default=0, ge=0)
    version_name: str = Field(default="1.0.0", max_length=32)
    apk_url: str = Field(default="", max_length=2048)
    title: str = Field(default="Установите приложение «Спасибо»", max_length=200)
    description: str = Field(
        default="Быстрее открывается, приходят push-уведомления и удобнее пользоваться с телефона.",
        max_length=2000,
    )
    release_notes: str = Field(default="", max_length=4000)
    update_title: str = Field(default="Доступно обновление «Спасибо»", max_length=200)
    update_description: str = Field(
        default="Установите новую версию — так приложение будет работать стабильнее.",
        max_length=2000,
    )


class InstallPromoPayload(BaseModel):
    """Кампания мягкой рекламы установки приложения (управляется из админки)."""

    enabled: bool = False
    desktop: bool = True
    ios: bool = True
    android_browser: bool = True
    admins_only: bool = False
    allowed_user_ids: List[int] = Field(default_factory=list)
    started_at: Optional[str] = None
    ends_at: Optional[str] = None


class InstallPromoUserStateResponse(BaseModel):
    """Состояние показа рекламы установки для текущего пользователя."""

    is_done: bool = False
    done_reason: Optional[str] = None
    snoozed_until: Optional[datetime] = None
    is_snoozed: bool = False
    can_show: bool = True


class InstallPromoDoneRequest(BaseModel):
    """Пометить цель рекламы установки выполненной."""

    reason: str = "done"


class ReferralCampaignPayload(BaseModel):
    """Настройки реферальной акции (бонусы, сроки, аудитория рекламы)."""

    enabled: bool = False
    started_at: Optional[str] = None
    ends_at: Optional[str] = None
    inactive_months: int = 3
    reactivation_min_days: int = 3
    reactivation_window_days: int = 7
    bonus_new_inviter: int = 15
    bonus_new_invitee: int = 15
    bonus_reactivate_inviter: int = 15
    bonus_reactivate_invitee: int = 15
    promo_admins_only: bool = False
    promo_allowed_user_ids: List[int] = Field(default_factory=list)


class ReferralInviteItem(BaseModel):
    """Одна запись о приглашённом в списке рефералов."""

    id: int
    invitee_id: int
    invitee_name: str
    kind: str
    kind_label: str
    status: str
    status_label: str
    attributed_at: Optional[datetime] = None
    rewarded_at: Optional[datetime] = None
    send_days_count: int = 0
    inviter_bonus: int = 0
    invitee_bonus: int = 0


class ReferralSummaryResponse(BaseModel):
    """Сводка рефералки для экрана профиля."""

    code: str
    share_path: str
    share_text: str = ""
    campaign_active: bool
    campaign: ReferralCampaignPayload
    invites: List[ReferralInviteItem] = Field(default_factory=list)
    rules: str = ""
    earned_spasibki: int = 0
    registered_count: int = 0
    invitees_count: int = 0


class ReferralAdminAttributionItem(BaseModel):
    """Одна атрибуция для админ-статистики рефералок."""

    id: int
    campaign_key: str
    inviter_id: int
    inviter_name: str
    inviter_code: Optional[str] = None
    invitee_id: int
    invitee_name: str
    invitee_status: str
    referred_by_code: Optional[str] = None
    referral_code_used: Optional[str] = None
    kind: str
    kind_label: str
    status: str
    status_label: str
    attributed_at: Optional[datetime] = None
    rewarded_at: Optional[datetime] = None
    inviter_bonus: int = 0
    invitee_bonus: int = 0
    send_days_count: int = 0


class ReferralAdminOrphanItem(BaseModel):
    """Пользователь с кодом приглашения, но без атрибуции."""

    user_id: int
    user_name: str
    user_status: str
    referred_by_code: str
    registration_date: Optional[datetime] = None


class ReferralAdminStatsResponse(BaseModel):
    """Полная статистика реферальной системы для админки."""

    total_attributions: int = 0
    rewarded_count: int = 0
    pending_count: int = 0
    in_progress_count: int = 0
    new_count: int = 0
    reactivation_count: int = 0
    total_inviter_bonuses: int = 0
    total_invitee_bonuses: int = 0
    orphan_count: int = 0
    attributions: List[ReferralAdminAttributionItem] = Field(default_factory=list)
    orphans: List[ReferralAdminOrphanItem] = Field(default_factory=list)


class ReferralClaimRequest(BaseModel):
    """Привязка по реферальному коду для существующего пользователя."""

    code: str


class ReferralClaimResponse(BaseModel):
    """Результат claim реферальной ссылки."""

    ok: bool
    message: str
    attribution: Optional[ReferralInviteItem] = None


class ReferralRepairReactivationRequest(BaseModel):
    """Админский ремонт реактивации по паре inviter/invitee."""

    inviter_id: int
    invitee_id: int
    attributed_on: Optional[date] = None


class ReferralPromoUserStateResponse(BaseModel):
    """Состояние показа рекламы рефералки."""

    is_done: bool = False
    done_reason: Optional[str] = None
    snoozed_until: Optional[datetime] = None
    is_snoozed: bool = False
    can_show: bool = True


class ReferralPromoDoneRequest(BaseModel):
    """Пометить рекламу рефералки просмотренной."""

    reason: str = "done"


class FairPlaySettingsPayload(BaseModel):
    """Глобальные настройки Fair Play."""

    enabled: bool = True


class FairPlaySettingsUpdate(BaseModel):
    """Обновление глобального переключателя Fair Play."""

    enabled: bool


class AppSettingsResponse(OrmBase):
    id: int
    season_theme: Literal['summer', 'winter']
    theme_assets: Optional[ThemeAssetsPayload] = None
    android_release: Optional[AndroidReleasePayload] = None
    install_promo: Optional[InstallPromoPayload] = None
    referral: Optional[ReferralCampaignPayload] = None
    fair_play: Optional[FairPlaySettingsPayload] = None
    frontend_build_id: Optional[str] = None


class AppSettingsUpdate(BaseModel):
    season_theme: Optional[Literal['summer', 'winter']] = None
    theme_assets: Optional[ThemeAssetsPayload] = None
    android_release: Optional[AndroidReleasePayload] = None
    install_promo: Optional[InstallPromoPayload] = None
    referral: Optional[ReferralCampaignPayload] = None
    fair_play: Optional[FairPlaySettingsPayload] = None

class TotalBalanceStats(BaseModel):
    total_balance: int

class LoginActivityStats(BaseModel):
    hourly_stats: dict[int, int]

class ActiveUserRatioStats(BaseModel):
    active_users: int
    inactive_users: int
    period_days: int
    total_users: int


class SessionStartRequest(BaseModel):
    """Метаданные клиента при старте сессии."""

    client_platform: Optional[Literal['desktop', 'ios', 'android']] = None
    client_shell: Optional[str] = Field(None, max_length=32)


class SessionBase(OrmBase):
    user_id: int

class SessionResponse(SessionBase):
    id: int
    session_start: datetime
    last_seen: datetime
    client_platform: Optional[str] = None
    client_shell: Optional[str] = None


class ClientPlatformStats(BaseModel):
    desktop: int
    ios: int
    android: int
    unknown: int


class ClientInstallStats(BaseModel):
    ios_pwa: int
    android_app: int


class ClientShellStats(BaseModel):
    browser: int
    ios_pwa: int
    android_app: int
    android_browser: int
    ios_browser: int
    telegram: int
    other: int


class ClientPlatformUserRow(BaseModel):
    id: int
    full_name: str
    phone_number: str
    email: Optional[str] = None
    position: str
    platform_label: str
    category: str


class ClientStatisticsResponse(BaseModel):
    total_users: int
    by_platform: ClientPlatformStats
    by_shell: ClientShellStats
    installs: ClientInstallStats
    users: List[ClientPlatformUserRow] = []


class ActiveSenderRow(BaseModel):
    user: UserResponse
    sent_count: int
    last_sent_at: Optional[datetime] = None


class ActiveSendersStats(BaseModel):
    period_days: int
    total_active: int
    senders: List[ActiveSenderRow]

class AverageSessionDurationStats(BaseModel):
    average_duration_minutes: float

class StatixBonusItemResponse(OrmBase):
    id: int
    name: str
    description: Optional[str] = None
    image_url: Optional[str] = None
    is_active: bool
    thanks_to_statix_rate: int
    min_bonus_per_step: int
    max_bonus_per_step: int
    bonus_step: int
    created_at: datetime
    updated_at: datetime

class StatixBonusItemUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    image_url: Optional[str] = None
    is_active: Optional[bool] = None
    thanks_to_statix_rate: Optional[int] = None
    min_bonus_per_step: Optional[int] = None
    max_bonus_per_step: Optional[int] = None
    bonus_step: Optional[int] = None

class StatixBonusPurchaseRequest(BaseModel):
    user_id: Optional[int] = None  # устарело: используется текущий пользователь из JWT
    bonus_amount: int  # Количество бонусов Statix для покупки

class TeamsBonusHistoryItem(BaseModel):
    id: int
    title: str
    meta: str
    amount_kopecks: int = 0
    amount_rub: str = ""
    amount_display: str = ""
    is_minus: bool = False
    show_amount: bool = True
    restaurant: str = ""
    order_ref: str = ""
    comment: str = ""
    created_at: str = ""
    cheque_detail: str = ""
    undone: bool = False


class TeamsBonusCardResponse(BaseModel):
    """Прокси карты Teams Bonus для экрана «Бонусная карта»."""

    integration_enabled: bool = False
    linked: bool = False
    integration_error: str = ""
    spasibo_user_id: str = ""
    public_number: str = ""
    short_code: str = ""
    short_code_display: str = ""
    balance_kopecks: int = 0
    balance_rub: str = "0"
    holder_name: str = ""
    card_url: str = ""
    color: str = "#00A8A8"
    template_url: str = ""
    logo_url: str = ""
    logo_custom: bool = False
    default_logo_url: str = ""
    barcode_value: str = ""
    barcode_svg: str = ""
    discount_percent: int = 0
    status: str = ""
    status_label: str = ""
    segment_name: str = ""
    use_days_label: str = ""
    use_days_active: list[str] = Field(default_factory=list)
    expires_on: str = ""
    history: list[TeamsBonusHistoryItem] = Field(default_factory=list)
    history_has_more: bool = False
    history_next_before: Optional[int] = None


class TeamsBonusHistoryPageResponse(BaseModel):
    items: list[TeamsBonusHistoryItem]
    has_more: bool
    next_before: Optional[int] = None


class TeamsBonusPartnerPlace(BaseModel):
    name: str
    addresses: list[str] = Field(default_factory=list)


class TeamsBonusPartnerCity(BaseModel):
    city: str
    places: list[TeamsBonusPartnerPlace] = Field(default_factory=list)


class TeamsBonusWeekdayChoice(BaseModel):
    value: str
    title: str


class TeamsBonusPartnersResponse(BaseModel):
    weekday_choices: list[TeamsBonusWeekdayChoice] = Field(default_factory=list)
    cities: list[TeamsBonusPartnerCity] = Field(default_factory=list)

class StatixBonusPurchaseResponse(BaseModel):
    message: str
    new_balance: int
    purchased_bonus_amount: int

class SharedGiftInvitationResponse(OrmBase):
    id: int
    buyer_id: int
    invited_user_id: int
    item_id: int
    status: str
    created_at: datetime
    expires_at: datetime
    accepted_at: Optional[datetime] = None
    rejected_at: Optional[datetime] = None
    buyer: UserBase
    invited_user: UserBase
    item: MarketItemBase

class CreateSharedGiftInvitationRequest(BaseModel):
    buyer_id: int
    invited_user_id: int
    item_id: int

class AcceptSharedGiftRequest(BaseModel):
    invitation_id: int
    user_id: int

class RejectSharedGiftRequest(BaseModel):
    invitation_id: int
    user_id: int

class SharedGiftInvitationActionResponse(BaseModel):
    message: str
    new_balance: Optional[int] = None

class SetUserCredentialsRequest(BaseModel):
    login: str
    password: str

class SetUserCredentialsResponse(BaseModel):
    message: str
    login: str
    user_id: int

class ApproveUserRegistrationResponse(BaseModel):
    """Ответ при одобрении регистрации пользователя."""

    user: UserResponse
    login: Optional[str] = None
    password: Optional[str] = None
    credentials_generated: bool = False
    """True, если логин/пароль созданы в этом запросе (не были заранее у веб-заявки)."""

    credentials_active: bool = False
    """True, если вход в веб разрешён (данные активированы)."""

class BulkSendCredentialsRequest(BaseModel):
    message: Optional[str] = ""
    include_active: bool = True
    include_blocked: bool = True
    regenerate_existing: bool = False

class BulkSendCredentialsResponse(BaseModel):
    message: str
    total_users: int
    credentials_generated: int
    messages_sent: int
    failed_users: List[int] = []

class BroadcastEmailRequest(BaseModel):
    """Рассылка одобренным пользователям: email, Telegram или оба канала.

    Если ``user_ids`` указан — рассылка ограничена этим списком (с учётом
    стандартных фильтров «есть валидный email» / «привязан Telegram»).
    """

    subject: str = Field(..., min_length=1, max_length=200)
    body: str = Field(..., min_length=1, max_length=20000)
    only_browser_users: bool = True
    append_login_url: bool = True
    include_web_credentials: bool = False
    send_email: bool = True
    send_telegram: bool = False
    user_ids: Optional[List[int]] = None

    @field_validator("subject", "body", mode="before")
    @classmethod
    def strip_whitespace(cls, v: object) -> str:
        if v is None:
            return ""
        return str(v).strip()

    @field_validator("subject")
    @classmethod
    def subject_no_newlines(cls, v: str) -> str:
        if "\n" in v or "\r" in v:
            raise ValueError("Тема письма не должна содержать переносы строк")
        return v

    @field_validator("user_ids")
    @classmethod
    def normalize_user_ids(cls, v):
        if v is None:
            return None
        ids = [int(x) for x in v if x is not None]
        ids = list(dict.fromkeys(ids))
        if not ids:
            raise ValueError(
                "Список user_ids пуст. Чтобы отправить всем, не передавайте поле"
            )
        return ids

    @model_validator(mode="after")
    def at_least_one_channel(self) -> "BroadcastEmailRequest":
        if not self.send_email and not self.send_telegram:
            raise ValueError("Выберите хотя бы один канал: email или Telegram")
        return self


class BroadcastEmailFailedItem(BaseModel):
    channel: Literal["email", "telegram"]
    target: str
    detail: str


class BroadcastRecipientReport(BaseModel):
    """Подробная запись о доставке для одного пользователя в одном канале.

    Поле ``reason`` — человекочитаемая русская формулировка (для UI и Excel),
    ``error_code`` — машинный код причины (для логики/группировки на фронте).
    """

    user_id: int
    channel: Literal["email", "telegram"]
    target: str
    name: str = ""
    first_name: str = ""
    last_name: str = ""
    department: str = ""
    position: str = ""
    phone: str = ""
    email: Optional[str] = None
    telegram_id: Optional[int] = None
    ok: bool = False
    skipped: bool = False
    skip_reason: Optional[str] = None
    error_code: Optional[str] = None
    reason: Optional[str] = None
    detail: Optional[str] = None


class BroadcastEmailResponse(BaseModel):
    message: str
    recipient_count_email: int = 0
    recipient_count_telegram: int = 0
    sent_ok_email: int = 0
    sent_ok_telegram: int = 0
    failed: List[BroadcastEmailFailedItem] = []
    recipients: List[BroadcastRecipientReport] = []


class BroadcastEmailPreviewResponse(BaseModel):
    recipient_count_email: int
    recipient_count_telegram: int


class BroadcastEligibleUser(BaseModel):
    """Кандидат на рассылку — для UI выбора получателей."""

    id: int
    first_name: str = ""
    last_name: str = ""
    email: Optional[str] = None
    telegram_id: Optional[int] = None
    department: str = ""
    position: str = ""
    browser_auth_enabled: bool = False
    email_available: bool = False
    telegram_available: bool = False
    telegram_no_dialog: bool = False


class BroadcastEligibleResponse(BaseModel):
    only_browser_users: bool
    users: List[BroadcastEligibleUser] = []
    total: int = 0
    available_email: int = 0
    available_telegram: int = 0
    telegram_no_dialog_count: int = 0


class BroadcastReportExportRequest(BaseModel):
    """Запрос на экспорт отчёта о рассылке в Excel.

    Сервер не хранит результаты последней рассылки между запросами, поэтому
    клиент возвращает в этот эндпоинт уже полученный отчёт целиком.
    """

    subject: str = ""
    sent_at: Optional[str] = None
    recipients: List[BroadcastRecipientReport] = []
    sent_ok_email: int = 0
    sent_ok_telegram: int = 0
    recipient_count_email: int = 0
    recipient_count_telegram: int = 0

class LocalGiftResponse(OrmBase):
    id: int
    user_id: int
    item_id: int
    purchase_id: int
    city: str
    website_url: str
    status: str
    reserved_amount: int
    created_at: datetime
    updated_at: datetime
    user: UserBase
    item: MarketItemBase

class LocalGiftApprovalRequest(BaseModel):
    local_purchase_id: int  # Оставляем старое название поля для совместимости с БД
    action: str  # 'approve' или 'reject'

class NotificationResponse(OrmBase):
    id: int
    user_id: int
    type: str
    title: str
    message: str
    is_read: bool
    created_at: datetime

class NotificationListResponse(BaseModel):
    items: List['NotificationResponse']
    total: int
    unread_count: int

class UnifiedPurchaseResponse(BaseModel):
    id: int
    purchase_type: str
    user_name: str
    user_id: int
    item_name: str
    item_id: Optional[int] = None
    amount: int
    status: str
    created_at: datetime
    city: Optional[str] = None
    website_url: Optional[str] = None
    # Данные покупателя (как в сообщении в Telegram)
    phone_number: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    position: Optional[str] = None
    email: Optional[str] = None
    telegram_username: Optional[str] = None

class UnifiedPurchaseListResponse(BaseModel):
    items: List['UnifiedPurchaseResponse']
    total: int


class AdminMediaUploadResponse(BaseModel):
    """Ответ после загрузки изображения в объектное хранилище (AVIF или GIF)."""

    url: str
    content_type: str = "image/avif"


class AdminMediaStatusResponse(BaseModel):
    """Доступность загрузки в S3-совместимое хранилище."""

    enabled: bool


class AdminPrizeImageUploadResponse(BaseModel):
    """Ответ после загрузки призовой картинки автовыдачи (JPEG)."""

    url: str
    content_type: str = "image/jpeg"
    folder_slug: str
    object_key: str


class AdminApkUploadResponse(BaseModel):
    """Ответ после загрузки APK в объектное хранилище."""

    url: str
    content_type: str = "application/vnd.android.package-archive"
    filename: str


class MarketItemReorderRequest(BaseModel):
    """Новый порядок товаров магазина после drag-and-drop."""

    ordered_ids: list[int] = Field(..., min_length=1)


class PushSubscriptionKeys(BaseModel):
    p256dh: str
    auth: str


class PushSubscribeRequest(BaseModel):
    endpoint: str = Field(..., min_length=10)
    keys: PushSubscriptionKeys


class PushUnsubscribeRequest(BaseModel):
    endpoint: str = Field(..., min_length=10)


class PushVapidPublicKeyResponse(BaseModel):
    public_key: str
    enabled: bool


class PushTestRequest(BaseModel):
    title: str = "Тестовое уведомление"
    body: str = "Push-канал «Спасибо» работает"
    url: str = "/"


class AndroidPushRegisterRequest(BaseModel):
    token: str = Field(..., min_length=20, max_length=4096)
    device_name: Optional[str] = Field(None, max_length=128)


class AndroidPushUnregisterRequest(BaseModel):
    token: str = Field(..., min_length=20, max_length=4096)


class AndroidPushConfigResponse(BaseModel):
    enabled: bool


class AndroidPushStatusResponse(BaseModel):
    fcm_enabled: bool
    tokens_registered: int
    ready: bool


class PushTestResponse(BaseModel):
    delivered: int
    web_delivered: int
    fcm_delivered: int
    fcm_tokens: int


FeedPostAttachmentKind = Literal["image", "document", "video"]


class FeedPostAttachmentInput(BaseModel):
    kind: FeedPostAttachmentKind
    url: str = Field(..., min_length=1, max_length=1024)
    filename: Optional[str] = Field(default=None, max_length=512)
    content_type: Optional[str] = Field(default=None, max_length=128)
    sort_order: int = 0


class FeedPostAttachmentResponse(FeedPostAttachmentInput):
    id: int
    model_config = ConfigDict(from_attributes=True)


class FeedPostPublisherCreate(BaseModel):
    """Публикация новости из PWA."""

    title: str = Field(..., min_length=1, max_length=255)
    body: Optional[str] = None
    is_pinned: bool = False
    is_published: bool = True
    audience: Literal["all", "ny_eligible"] = "all"
    attachments: list[FeedPostAttachmentInput] = Field(default_factory=list)


class FeedPostPublisherUpdate(BaseModel):
    """Редактирование новости из PWA."""

    title: Optional[str] = Field(default=None, min_length=1, max_length=255)
    body: Optional[str] = None
    is_pinned: Optional[bool] = None
    audience: Optional[Literal["all", "ny_eligible"]] = None
    attachments: Optional[list[FeedPostAttachmentInput]] = None


class FeedPostAuthor(BaseModel):
    id: int
    first_name: Optional[str] = None
    last_name: str
    username: Optional[str] = None
    telegram_photo_url: Optional[str] = None
    model_config = ConfigDict(from_attributes=True)


class FeedPostEngagement(BaseModel):
    """Просмотры и реакции новости."""

    view_count: int = 0
    reaction_counts: dict[str, int] = Field(default_factory=dict)
    my_reaction: Optional[str] = None


class FeedPostReactionRequest(BaseModel):
    """Запрос на установку/снятие реакции."""

    emoji: str = Field(..., min_length=1, max_length=16)


class FeedPostViewResponse(BaseModel):
    """Ответ после регистрации просмотра."""

    view_count: int


class FeedPostResponse(BaseModel):
    id: int
    title: str
    body: Optional[str] = None
    is_pinned: bool
    pin_order: int
    is_published: bool
    audience: str = "all"
    created_by_user_id: Optional[int] = None
    author: Optional[FeedPostAuthor] = None
    published_at: datetime
    created_at: datetime
    updated_at: datetime
    attachments: list[FeedPostAttachmentResponse] = Field(default_factory=list)
    view_count: int = 0
    reaction_counts: dict[str, int] = Field(default_factory=dict)
    my_reaction: Optional[str] = None


class UnifiedFeedEntry(BaseModel):
    kind: Literal["post", "transaction", "birthday"]
    timestamp: datetime
    post: Optional[FeedPostResponse] = None
    transaction: Optional[FeedItem] = None
    birthday: Optional["BirthdayFeedItem"] = None


class UnifiedFeedPageResponse(BaseModel):
    """Страница ленты с признаком наличия следующей порции."""

    items: list[UnifiedFeedEntry]
    offset: int
    limit: int
    has_more: bool


class LeaderboardPageResponse(BaseModel):
    items: list["LeaderboardItem"]
    offset: int
    limit: int
    has_more: bool


class RouletteHistoryPageResponse(BaseModel):
    items: list["RouletteWinResponse"]
    offset: int
    limit: int
    has_more: bool


class BirthdayFeedItem(BaseModel):
    user_id: int
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    username: Optional[str] = None
    telegram_photo_url: Optional[str] = None
    bonus_amount: int = 15
    display_name: str


class AdminDocumentUploadResponse(BaseModel):
    url: str
    filename: str
    content_type: str
