// frontend/src/api.js
import axios from 'axios';
import {
  ADMIN_PANEL_TOKEN_KEY,
  ADMIN_PANEL_USER_KEY,
} from './constants/adminPanelStorage.js';

const API_BASE_URL = import.meta.env.VITE_API_URL ?? '';

/**
 * Базовый URL API (для Android-моста и абсолютных ссылок).
 * На стенде VITE_API_URL часто пустой — тогда API на том же origin, что и PWA.
 */
export function getApiBaseUrl() {
  const configured = API_BASE_URL.replace(/\/$/, '');
  if (configured) {
    return configured;
  }
  if (typeof window !== 'undefined' && window.location?.origin) {
    return window.location.origin.replace(/\/$/, '');
  }
  return '';
}

export const getTelegramPhotoProxyUrl = (photoUrl, userId) => {
  if (!photoUrl) return '';
  if (photoUrl.includes('/telegram/photo-proxy?')) return photoUrl;
  if (photoUrl.startsWith('/users/')) {
    return resolveAvatarUrl(photoUrl, userId);
  }

  const base = API_BASE_URL.replace(/\/$/, '');
  let path = `${base}/telegram/photo-proxy?url=${encodeURIComponent(photoUrl)}`;
  if (userId != null && userId !== '') {
    path += `&user_id=${encodeURIComponent(String(userId))}`;
  }
  return path;
};

/** URL аватара: локальный /users/{id}/avatar или прокси Telegram. */
export const resolveAvatarUrl = (photoUrl, userId) => {
  if (!photoUrl) return '';
  if (photoUrl.startsWith('/users/')) {
    const base = API_BASE_URL.replace(/\/$/, '');
    return `${base}${photoUrl}`;
  }
  if (photoUrl.startsWith('http://') || photoUrl.startsWith('https://')) {
    return getTelegramPhotoProxyUrl(photoUrl, userId);
  }
  return photoUrl;
};

// Таймаут axios предохраняет UI от «вечно крутящегося» состояния, если
// какой-то API-запрос завис (например, при холодном старте бэкенда или
// проблемах с сетью). 20 секунд достаточно даже для тяжёлых отчётов и
// первого старта с миграциями, но при этом UI не виснет минутами.
const apiClient = axios.create({
  baseURL: API_BASE_URL,
  timeout: 20000,
});

/**
 * Возвращает заголовки авторизации (X-Telegram-Id или X-User-Id).
 * В Telegram WebApp использует telegram user id, в браузере — userId из localStorage.
 */
export function getAuthHeaders() {
  const telegramId = window.Telegram?.WebApp?.initDataUnsafe?.user?.id;
  if (telegramId != null && telegramId !== '') {
    return { headers: { 'X-Telegram-Id': String(telegramId) } };
  }
  const adminPanelToken = localStorage.getItem(ADMIN_PANEL_TOKEN_KEY);
  if (adminPanelToken) {
    return { headers: { Authorization: `Bearer ${adminPanelToken}` } };
  }
  const userId = localStorage.getItem('userId');
  if (userId) {
    return { headers: { 'X-User-Id': userId } };
  }
  return {};
}

// Интерсептор: на каждый запрос подставляем авторизацию (Mini App часто монтируется до стабильного initData).
apiClient.interceptors.request.use(
  (config) => {
    const tgId = window.Telegram?.WebApp?.initDataUnsafe?.user?.id;
    if (tgId != null && tgId !== '' && !config.headers['X-Telegram-Id']) {
      config.headers['X-Telegram-Id'] = String(tgId);
    }
    const userId = localStorage.getItem('userId');
    if (userId && !config.headers['X-Telegram-Id'] && !config.headers['X-User-Id']) {
      config.headers['X-User-Id'] = userId;
    }
    const adminPanelToken = localStorage.getItem(ADMIN_PANEL_TOKEN_KEY);
    if (adminPanelToken && !config.headers.Authorization) {
      config.headers.Authorization = `Bearer ${adminPanelToken}`;
    }
    return config;
  },
  (error) => {
    return Promise.reject(error);
  }
);

// --- Существующие функции (без изменений) ---

// --- ФУНКЦИЯ ДЛЯ ВХОДА ЧЕРЕЗ БРАУЗЕР / ПРИВЯЗКИ TELEGRAM ---
export const loginUser = (login, password, telegramId = null, telegramPhotoUrl = null) => {
  const headers = {};
  if (telegramId) {
    headers['X-Telegram-Id'] = String(telegramId);
  }
  if (telegramPhotoUrl) {
    headers['X-Telegram-Photo-Url'] = telegramPhotoUrl;
  }
  return apiClient.post('/users/auth/login', { login, password }, { headers });
};

export const checkUserStatus = (telegramId) => {
  return apiClient.get('/users/me', {
    headers: { 'X-Telegram-Id': telegramId },
  });
};

// --- ФУНКЦИЯ ДЛЯ ПОЛУЧЕНИЯ ПОЛЬЗОВАТЕЛЯ ПО USER ID (для браузерной авторизации) ---
export const checkUserStatusById = (userId) => {
  return apiClient.get('/users/me', {
    headers: { 'X-User-Id': userId },
  });
};

/** Вход в админ-панель: email из ADMIN_EMAILS, пароль ADMIN_PANEL_PASSWORD на сервере. */
export function loginAdminPanel(email, password) {
  return apiClient.post('/admin/auth/login', { email, password });
}

/** Проверка Bearer и актуальный профиль панели. */
export function getAdminPanelMe() {
  const token = localStorage.getItem(ADMIN_PANEL_TOKEN_KEY);
  return apiClient.get('/admin/auth/me', {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
}

export function clearAdminPanelAuth() {
  localStorage.removeItem(ADMIN_PANEL_TOKEN_KEY);
  localStorage.removeItem(ADMIN_PANEL_USER_KEY);
}

export const registerUser = (telegramId, userData) => {
  const headers = {};
  if (telegramId) {
    headers['X-Telegram-Id'] = telegramId;
  }
  return apiClient.post('/users/auth/register', userData, {
    headers,
  });
};

export function sendAccountRecoveryCode(recoveryToken) {
  return apiClient.post('/users/auth/recover/send-code', {
    recovery_token: recoveryToken,
  });
}

export function confirmAccountRecovery(recoveryToken, code, newPassword) {
  return apiClient.post('/users/auth/recover/confirm', {
    recovery_token: recoveryToken,
    code,
    new_password: newPassword,
  });
}

export const getAllUsers = (telegramId) => {
  const headers = {};
  if (telegramId) {
    // Если передан telegramId, используем его
    headers['X-Telegram-Id'] = telegramId;
  } else {
    // Иначе используем userId из localStorage (для браузерной авторизации)
    const userId = localStorage.getItem('userId');
    if (userId) {
      headers['X-User-Id'] = userId;
    }
  }
  return apiClient.get('/users/', {
    headers,
  });
};

export const transferPoints = (transferData) => {
  return apiClient.post('/points/transfer', transferData);
};

export const requestProfileUpdate = (updateData) =>
  apiClient.post('/users/me/request-update', updateData, getAuthHeaders());

export const updateMe = (updateData) =>
  apiClient.put('/users/me', updateData, getAuthHeaders());

export const getFeed = ({ offset = 0, limit = 20 } = {}) =>
  apiClient.get('/feed', {
    ...getAuthHeaders(),
    params: { offset, limit },
  });

export const createFeedPost = (payload) =>
  apiClient.post('/feed-posts', payload, {
    ...getAuthHeaders(),
    timeout: 60000,
  });

export const updateFeedPost = (postId, payload) =>
  apiClient.put(`/feed-posts/${postId}`, payload, getAuthHeaders());

export const publishFeedPost = (postId) =>
  apiClient.post(`/feed-posts/${postId}/publish`, {}, {
    ...getAuthHeaders(),
    timeout: 60000,
  });

export const pinFeedPost = (postId) =>
  apiClient.post(`/feed-posts/${postId}/pin`, {}, getAuthHeaders());

export const unpinFeedPost = (postId) =>
  apiClient.post(`/feed-posts/${postId}/unpin`, {}, getAuthHeaders());

export const getInstallPromoUserState = () =>
  apiClient.get('/users/me/install-promo-state', getAuthHeaders());

export const snoozeInstallPromoUserState = () =>
  apiClient.post('/users/me/install-promo-state/snooze', {}, getAuthHeaders());

export const markInstallPromoUserDone = (reason = 'done') =>
  apiClient.post('/users/me/install-promo-state/done', { reason }, getAuthHeaders());

export const getMyReferral = () =>
  apiClient.get('/referral/me', getAuthHeaders());

export const claimReferral = (code) =>
  apiClient.post('/referral/claim', { code }, getAuthHeaders());

export const getReferralPromoState = () =>
  apiClient.get('/referral/promo-state', getAuthHeaders());

export const snoozeReferralPromo = () =>
  apiClient.post('/referral/promo-state/snooze', {}, getAuthHeaders());

export const markReferralPromoDone = (reason = 'done') =>
  apiClient.post('/referral/promo-state/done', { reason }, getAuthHeaders());

export const getAdminReferralStats = () =>
  apiClient.get('/admin/referral/stats', getAuthHeaders());

export const registerFeedPostView = (postId) =>
  apiClient.post(`/feed-posts/${postId}/view`, {}, getAuthHeaders());

export const toggleFeedPostReaction = (postId, emoji) =>
  apiClient.post(`/feed-posts/${postId}/reactions`, { emoji }, getAuthHeaders());

export const getAdminFeedPosts = () =>
  apiClient.get('/admin/feed-posts', getAuthHeaders());

export const deleteFeedPost = (postId) =>
  apiClient.delete(`/admin/feed-posts/${postId}`, getAuthHeaders());

export const uploadFeedPostImage = (file) => {
  const formData = new FormData();
  formData.append('file', file);
  return apiClient.post('/feed-posts/media/upload', formData, {
    headers: { ...getAuthHeaders().headers },
  });
};

export const uploadFeedPostDocument = (file) => {
  const formData = new FormData();
  formData.append('file', file);
  return apiClient.post('/feed-posts/documents/upload', formData, {
    headers: { ...getAuthHeaders().headers },
  });
};

export const uploadFeedPostVideo = (file) => {
  const formData = new FormData();
  formData.append('file', file);
  return apiClient.post('/feed-posts/videos/upload', formData, {
    headers: { ...getAuthHeaders().headers },
  });
};

export const getLeaderboard = ({ period, type, offset = 0, limit = 20 }) =>
  apiClient.get('/leaderboard/', {
    ...getAuthHeaders(),
    params: { period, type, offset, limit },
  });

export const getMyRank = ({ period, type }) =>
  apiClient.get(`/leaderboard/my-rank?period=${period}&type=${type}`, getAuthHeaders());

export const getLeaderboardStatus = () =>
  apiClient.get('/leaderboard/status', getAuthHeaders());

export const getMarketItems = () => apiClient.get('/market/items');

/**
 * Покупка товара. Покупатель определяется по заголовкам авторизации.
 * Старый вызов purchaseItem(telegramId, itemId) тоже поддерживается.
 */
export function purchaseItem(userIdOrItemId, maybeItemId) {
  const itemId = maybeItemId !== undefined ? maybeItemId : userIdOrItemId;
  return apiClient.post('/market/purchase', { item_id: itemId }, getAuthHeaders());
}

/**
 * Локальный подарок. Покупатель — из авторизации.
 * Старый вызов purchaseLocalItem(telegramId, itemId, city, url) поддерживается.
 */
export function purchaseLocalItem(userIdOrItemId, maybeItemId, maybeCity, maybeWebsiteUrl) {
  const hasLegacyUserId = maybeWebsiteUrl !== undefined;
  const itemId = hasLegacyUserId ? maybeItemId : userIdOrItemId;
  const city = hasLegacyUserId ? maybeCity : maybeItemId;
  const websiteUrl = hasLegacyUserId ? maybeWebsiteUrl : maybeCity;
  return apiClient.post(
    '/market/local-purchase',
    { item_id: itemId, city, website_url: websiteUrl },
    getAuthHeaders()
  );
}

export const getMyPurchases = () =>
  apiClient.get('/market/purchases/me', getAuthHeaders());

export const getFavoriteItemIds = () =>
  apiClient.get('/market/favorites/ids', getAuthHeaders());

export const getFavoriteMarketItems = () =>
  apiClient.get('/market/favorites', getAuthHeaders());

export const addFavoriteItem = (itemId) =>
  apiClient.post(`/market/favorites/${itemId}`, {}, getAuthHeaders());

export const removeFavoriteItem = (itemId) =>
  apiClient.delete(`/market/favorites/${itemId}`, getAuthHeaders());

export const getUserTransactions = (userId) => {
  return apiClient.get(`/users/${userId}/transactions`);
};

export const addPointsToAll = (data) =>
  apiClient.post('/admin/add-points', data, getAuthHeaders());

export const createMarketItem = (itemData) =>
  apiClient.post('/admin/market-items', itemData, {
    ...getAuthHeaders(),
    timeout: 60000,
  });

export const getBanners = () => apiClient.get('/banners');

// Завершающий слэш обязателен: иначе PUT попадает не в APIRouter, а в SPA catch-all → 405.
export const getAppSettings = () => apiClient.get('/app-settings/');

export const updateAppSettings = (settingsData) =>
  apiClient.put('/app-settings/', settingsData, getAuthHeaders());

export const getAllBanners = () =>
  apiClient.get('/admin/banners', getAuthHeaders());

export const createBanner = (bannerData) =>
  apiClient.post('/admin/banners', bannerData, getAuthHeaders());

export const updateBanner = (bannerId, bannerData) =>
  apiClient.put(`/admin/banners/${bannerId}`, bannerData, getAuthHeaders());

export const deleteBanner = (bannerId) =>
  apiClient.delete(`/admin/banners/${bannerId}`, getAuthHeaders());

export const getAdminMediaStatus = () =>
  apiClient.get('/admin/media/status', getAuthHeaders());

export const uploadAdminMedia = (file) => {
  const formData = new FormData();
  formData.append('file', file);
  return apiClient.post('/admin/media/upload', formData, {
    headers: {
      ...getAuthHeaders().headers,
    },
  });
};

/** Загрузка APK для Android-релиза (админка). */
export const uploadAdminApk = (file) => {
  const formData = new FormData();
  formData.append('file', file);
  return apiClient.post('/admin/media/upload-apk', formData, {
    headers: {
      ...getAuthHeaders().headers,
    },
  });
};

/** Призовая картинка автовыдачи: JPEG в папке товара (не AVIF). */
export const uploadPrizeImage = (file, productName) => {
  const formData = new FormData();
  formData.append('file', file);
  return apiClient.post(
    `/admin/media/upload-prize-image?product_name=${encodeURIComponent(productName)}`,
    formData,
    {
      headers: {
        ...getAuthHeaders().headers,
      },
    },
  );
};

export const getAllMarketItems = () =>
  apiClient.get('/admin/market-items', getAuthHeaders());

export const reorderMarketItems = (orderedIds) =>
  apiClient.put(
    '/admin/market-items/reorder',
    { ordered_ids: orderedIds },
    getAuthHeaders(),
  );

export const updateMarketItem = (itemId, itemData) =>
  apiClient.put(`/admin/market-items/${itemId}`, itemData, {
    ...getAuthHeaders(),
    timeout: 60000,
  });

export const archiveMarketItem = (itemId) =>
  apiClient.delete(`/admin/market-items/${itemId}`, getAuthHeaders());

export const getArchivedMarketItems = () =>
  apiClient.get('/admin/market-items/archived', getAuthHeaders());

export const restoreMarketItem = (itemId) =>
  apiClient.post(`/admin/market-items/${itemId}/restore`, {}, getAuthHeaders());

export const assembleTickets = () =>
  apiClient.post('/roulette/assemble', {}, getAuthHeaders());

export const spinRoulette = () =>
  apiClient.post('/roulette/spin', {}, getAuthHeaders());

export const getRouletteHistory = ({ offset = 0, limit = 20 } = {}) =>
  apiClient.get('/roulette/history', {
    ...getAuthHeaders(),
    params: { offset, limit },
  });

export const addTicketsToAll = (data) =>
  apiClient.post('/admin/add-tickets', data, getAuthHeaders());

export const resetDailyTransferLimits = () =>
  apiClient.post('/admin/reset-daily-transfer-limits', {}, getAuthHeaders());

export const deleteUserCard = () =>
  apiClient.delete('/users/me/card', getAuthHeaders());

export const searchUsers = (query) =>
  apiClient.get(`/users/search/?query=${query}`, getAuthHeaders());

export const adminGetAllUsers = () =>
  apiClient.get('/admin/users', getAuthHeaders());

export const adminUpdateUser = (userId, userData) =>
  apiClient.put(`/admin/users/${userId}`, userData, getAuthHeaders());

export const adminGetUserTeamsBonusCard = (userId) =>
  apiClient.get(`/admin/users/${userId}/teams-bonus-card`, getAuthHeaders());

export const adminDeleteUser = (userId) =>
  apiClient.delete(`/admin/users/${userId}`, getAuthHeaders());

// --- ФУНКЦИИ ДЛЯ УПРАВЛЕНИЯ РЕГИСТРАЦИЯМИ ---
export const getPendingUsers = () =>
  apiClient.get('/admin/users/pending', getAuthHeaders());

export const approveUserRegistration = (userId) =>
  apiClient.post(`/admin/users/${userId}/approve`, {}, getAuthHeaders());

export const rejectUserRegistration = (userId) =>
  apiClient.post(`/admin/users/${userId}/reject`, {}, getAuthHeaders());

// --- ФУНКЦИИ ДЛЯ УПРАВЛЕНИЯ УЧЕТНЫМИ ДАННЫМИ ---
export const setUserCredentials = (userId, credentials) =>
  apiClient.post(`/admin/users/${userId}/set-credentials`, credentials, getAuthHeaders());

export const bulkSendCredentials = (requestData) =>
  apiClient.post('/admin/users/bulk-send-credentials', requestData, getAuthHeaders());

export const getBroadcastEmailPreview = (onlyBrowserUsers) =>
  apiClient.get('/admin/users/broadcast-email/preview', {
    params: { only_browser_users: onlyBrowserUsers },
    ...getAuthHeaders(),
  });

export const getBroadcastEligibleUsers = (onlyBrowserUsers) =>
  apiClient.get('/admin/users/broadcast/eligible', {
    params: { only_browser_users: onlyBrowserUsers },
    ...getAuthHeaders(),
  });

export const broadcastEmail = (payload) =>
  apiClient.post('/admin/users/broadcast-email', payload, getAuthHeaders());

export const exportBroadcastReport = (payload) =>
  apiClient.post('/admin/users/broadcast/export-report', payload, {
    ...getAuthHeaders(),
    responseType: 'blob',
  });

// --- НОВЫЕ ФУНКЦИИ ДЛЯ СТАТИСТИКИ АДМИН-ПАНЕЛИ ---

// Добавляем startDate и endDate в параметры
export const getGeneralStats = (startDate, endDate) => {
    const params = new URLSearchParams();
    if (startDate) params.append('start_date', startDate);
    if (endDate) params.append('end_date', endDate);

    return apiClient.get(`/admin/statistics/general?${params.toString()}`, getAuthHeaders());
};

export const getDashboardStats = (startDate, endDate) => {
    const params = new URLSearchParams();
    if (startDate) params.append('start_date', startDate);
    if (endDate) params.append('end_date', endDate);

    return apiClient.get(`/admin/statistics/dashboard?${params.toString()}`, getAuthHeaders());
};

export const getFairPlayUsers = (sanction = 'all') =>
  apiClient.get(`/admin/fair-play/users?sanction=${sanction}`, getAuthHeaders());

export function getFairPlaySettings() {
  return apiClient.get('/admin/fair-play/settings', getAuthHeaders());
}

export function updateFairPlaySettings(enabled) {
  return apiClient.put('/admin/fair-play/settings', { enabled }, getAuthHeaders());
}

export const fairPlayLiftBan = (userId) =>
  apiClient.post(`/admin/fair-play/users/${userId}/lift-ban`, {}, getAuthHeaders());

export const fairPlayLiftLimit = (userId) =>
  apiClient.post(`/admin/fair-play/users/${userId}/lift-limit`, {}, getAuthHeaders());

export const fairPlayClearSuspicious = (userId) =>
  apiClient.post(`/admin/fair-play/users/${userId}/clear-suspicious`, {}, getAuthHeaders());

export const fairPlayResetStrikes = (userId) =>
  apiClient.post(`/admin/fair-play/users/${userId}/reset-strikes`, {}, getAuthHeaders());

export const getHourlyActivityStats = (startDate, endDate) => {
    const params = new URLSearchParams();
    if (startDate) params.append('start_date', startDate);
    if (endDate) params.append('end_date', endDate);

  return apiClient.get(`/admin/statistics/hourly_activity?${params.toString()}`, getAuthHeaders());
};

export const getUserEngagementStats = () => {
  return apiClient.get('/admin/statistics/user_engagement', getAuthHeaders());
};

export const getPopularItemsStats = () => {
  return apiClient.get('/admin/statistics/popular_items', getAuthHeaders());
};

export const getPurchaseReport = () =>
  apiClient.get('/admin/statistics/purchases', getAuthHeaders());

export const exportPurchaseReport = () =>
  apiClient.get('/admin/statistics/purchases/export', {
    ...getAuthHeaders(),
    responseType: 'blob',
    timeout: 120000,
  });

export const getFavoriteItemsStats = () => {
  return apiClient.get('/admin/statistics/favorite_items', getAuthHeaders());
};

export const getInactiveUsers = (periodDays = 30) => {
  return apiClient.get('/admin/statistics/inactive_users', {
    ...getAuthHeaders(),
    params: { period_days: periodDays },
  });
};

export const getClientStatistics = () =>
  apiClient.get('/admin/statistics/client_stats', getAuthHeaders());

export const getActiveSendersStats = (periodDays = 30) =>
  apiClient.get('/admin/statistics/active_senders', {
    ...getAuthHeaders(),
    params: { period_days: periodDays },
  });

export const exportActiveSenders = (periodDays = 30) =>
  apiClient.get('/admin/statistics/active_senders/export', {
    ...getAuthHeaders(),
    params: { period_days: periodDays },
    responseType: 'blob',
  });

export const exportInactiveUsers = (periodDays = 30) =>
  apiClient.get('/admin/statistics/inactive_users/export', {
    ...getAuthHeaders(),
    params: { period_days: periodDays },
    responseType: 'blob',
  });

export const getTotalBalance = () => {
  return apiClient.get('/admin/statistics/total_balance', getAuthHeaders());
};

export const getLoginActivityStats = (startDate, endDate) => {
    const params = new URLSearchParams();
    if (startDate) params.append('start_date', startDate);
    if (endDate) params.append('end_date', endDate);

    return apiClient.get(`/admin/statistics/login_activity?${params.toString()}`, getAuthHeaders());
};

export const getActiveUserRatio = (periodDays = 30) =>
  apiClient.get('/admin/statistics/active_user_ratio', {
    ...getAuthHeaders(),
    params: { period_days: periodDays },
  });

// --- НОВЫЙ БЛОК ДЛЯ ЭКСПОРТА ---

export const exportUserEngagement = () => {
    return apiClient.get('/admin/statistics/user_engagement/export', {
        ...getAuthHeaders(), // Добавляем заголовки аутентификации
        responseType: 'blob', // <-- ВАЖНО: указываем, что мы ожидаем файл
    });
};

// --- ВЫГРУЗКА СВОДНОГО ОТЧЕТА ---
export const exportConsolidatedReport = (startDate, endDate) => {
    // Формируем строку с параметрами дат
    const params = new URLSearchParams();
    if (startDate) params.append('start_date', startDate);
    if (endDate) params.append('end_date', endDate);

    return apiClient.get(`/admin/statistics/export/consolidated?${params.toString()}`, {
        ...getAuthHeaders(),
        responseType: 'blob', // Указываем, что ждем файл
    });
};

// --- ВЫГРУЗКА ВСЕГО СПИСКА ПОЛЬЗОВАТЕЛЕЙ ---
export const exportAllUsers = () => {
    return apiClient.get('/admin/users/export', {
        ...getAuthHeaders(),
        responseType: 'blob',
        timeout: 120000,
    });
};

export const exportClientPlatformUsers = () =>
  apiClient.get('/admin/statistics/client_stats/export', {
    ...getAuthHeaders(),
    responseType: 'blob',
    timeout: 120000,
  });

// --- НОВЫЕ ФУНКЦИИ ДЛЯ РАБОТЫ С СЕССИЯМИ ---

export const startSession = (clientProfile = {}) =>
  apiClient.post('/sessions/start', clientProfile, getAuthHeaders());

export const pingSession = (sessionId) =>
  apiClient.put(`/sessions/ping/${sessionId}`, {}, getAuthHeaders());

export const getAverageSessionDuration = (startDate, endDate) => {
    const params = new URLSearchParams();
    if (startDate) params.append('start_date', startDate);
    if (endDate) params.append('end_date', endDate);

    return apiClient.get(`/admin/statistics/average_session_duration?${params.toString()}`, getAuthHeaders());
};

// --- ОБУЧАЮЩИЕ ИСТОРИИ ---
export const completeOnboarding = () =>
  apiClient.post('/users/me/complete-onboarding', {}, getAuthHeaders());

export const deleteMarketItemPermanently = (itemId) =>
  apiClient.delete(`/admin/market-items/${itemId}/permanent`, getAuthHeaders());

/** Удаляет один невыданный код/сертификат товара. */
export function deleteMarketItemCode(itemId, codeId) {
  return apiClient.delete(
    `/admin/market-items/${itemId}/codes/${codeId}`,
    getAuthHeaders()
  );
}

/** Удаляет несколько невыданных кодов/сертификатов. */
export function deleteMarketItemCodes(itemId, codeIds) {
  return apiClient.post(
    `/admin/market-items/${itemId}/codes/delete`,
    { code_ids: codeIds },
    getAuthHeaders()
  );
}

// --- API ФУНКЦИИ ДЛЯ STATIX BONUS ---
export const getStatixBonusItem = () => {
    return apiClient.get('/market/statix-bonus');
};

export const purchaseStatixBonus = (bonusAmount) =>
  apiClient.post(
    '/market/statix-bonus/purchase',
    { bonus_amount: bonusAmount },
    getAuthHeaders()
  );

export const getTeamsBonusCard = () =>
  apiClient.get('/users/me/teams-bonus-card', getAuthHeaders());

export const getTeamsBonusHistory = (before, limit = 10) =>
  apiClient.get('/users/me/teams-bonus-history', {
    ...getAuthHeaders(),
    params: { before, limit },
  });

export const getTeamsBonusPartners = () =>
  apiClient.get('/users/me/teams-bonus-partners', getAuthHeaders());

// --- Функции для работы с Redis кешем ---

/**
 * Получает значение из кеша Redis
 * @param {string} key - Ключ кеша (feed, market, leaderboard, banners, history)
 */
export const getCache = (key) =>
  apiClient.get(`/cache/${key}`, getAuthHeaders());

/**
 * Устанавливает значение в кеш Redis
 * @param {string} key - Ключ кеша
 * @param {any} value - Значение для сохранения
 * @param {number} ttl - Время жизни в секундах (опционально)
 */
export const setCache = (key, value, ttl = null) =>
  apiClient.post(`/cache/${key}`, { key, value, ttl }, getAuthHeaders());

/**
 * Удаляет значение из кеша Redis
 * @param {string} key - Ключ кеша
 */
export const deleteCache = (key) =>
  apiClient.delete(`/cache/${key}`, getAuthHeaders());

/**
 * Очищает весь кеш пользователя
 */
export const clearAllCache = () =>
  apiClient.delete('/cache/', getAuthHeaders());

// --- АДМИН API ДЛЯ STATIX BONUS ---
export const getStatixBonusSettings = () =>
  apiClient.get('/admin/statix-bonus', getAuthHeaders());

export const updateStatixBonusSettings = (settings) =>
  apiClient.put('/admin/statix-bonus', settings, getAuthHeaders());

export const adminGenerateLeaderboardBanners = () =>
  apiClient.post('/admin/generate-leaderboard-banners', {}, getAuthHeaders());

export const adminGenerateTestLeaderboardBanners = () =>
  apiClient.post('/admin/generate-test-banners', {}, getAuthHeaders());

// --- API ДЛЯ СОВМЕСТНЫХ ПОДАРКОВ ---
export const createSharedGiftInvitation = (invitationData) => {
    return apiClient.post('/shared-gifts/invite', invitationData);
};

export const getUserSharedGiftInvitations = (userId, status = null) => {
    const params = status ? `?status=${status}` : '';
    return apiClient.get(`/shared-gifts/invitations/${userId}${params}`);
};

export const acceptSharedGiftInvitation = (invitationId, userId) => {
    return apiClient.post('/shared-gifts/accept', {
        invitation_id: invitationId,
        user_id: userId
    });
};

export const rejectSharedGiftInvitation = (invitationId, userId) => {
    return apiClient.post('/shared-gifts/reject', {
        invitation_id: invitationId,
        user_id: userId
    });
};

export const cleanupExpiredSharedGiftInvitations = () =>
  apiClient.post('/shared-gifts/cleanup', {}, getAuthHeaders());

// --- ФУНКЦИЯ ДЛЯ ИЗМЕНЕНИЯ ПАРОЛЯ ---
export const changePassword = (currentPassword, newPassword) =>
  apiClient.post('/users/me/change-password', { current_password: currentPassword, new_password: newPassword }, getAuthHeaders());

// --- АДМИН API ДЛЯ УПРАВЛЕНИЯ ПОКУПКАМИ И СОГЛАСОВАНИЯМИ ---
export const getPendingLocalPurchases = () =>
  apiClient.get('/admin/local-purchases/pending', getAuthHeaders());

export const getPendingProfileUpdates = () =>
  apiClient.get('/admin/profile-updates/pending', getAuthHeaders());

export const approveLocalPurchase = (purchaseId) =>
  apiClient.post(`/admin/local-purchases/${purchaseId}/approve`, {}, getAuthHeaders());

export const rejectLocalPurchase = (purchaseId) =>
  apiClient.post(`/admin/local-purchases/${purchaseId}/reject`, {}, getAuthHeaders());

export const approveProfileUpdate = (updateId) =>
  apiClient.post(`/admin/profile-updates/${updateId}/approve`, {}, getAuthHeaders());

export const rejectProfileUpdate = (updateId) =>
  apiClient.post(`/admin/profile-updates/${updateId}/reject`, {}, getAuthHeaders());

// --- АДМИН API ДЛЯ УПРАВЛЕНИЯ ПАРОЛЯМИ ПОЛЬЗОВАТЕЛЕЙ ---
export const adminChangeUserPassword = (userId, newPassword) =>
  apiClient.post(`/admin/users/${userId}/change-password`, { new_password: newPassword }, getAuthHeaders());

export const adminDeleteUserPassword = (userId) =>
  apiClient.delete(`/admin/users/${userId}/password`, getAuthHeaders());

// --- NOTIFICATIONS ---
export const getNotifications = (type = null, page = 1) => {
  const params = { page };
  if (type) params.type = type;
  return apiClient.get('/notifications', { ...getAuthHeaders(), params });
};

export const getUnreadNotificationCount = () =>
  apiClient.get('/notifications/unread-count', getAuthHeaders());

export const markNotificationRead = (notificationId) =>
  apiClient.put(`/notifications/${notificationId}/read`, null, getAuthHeaders());

export const markAllNotificationsRead = () =>
  apiClient.put('/notifications/read-all', null, getAuthHeaders());

// --- WEB PUSH ---
export const getVapidPublicKey = () =>
  apiClient.get('/push/vapid-public-key', getAuthHeaders()).then((res) => res.data);

export const subscribePush = (payload) =>
  apiClient.post('/push/subscribe', payload, getAuthHeaders());

export const unsubscribePush = (endpoint) =>
  apiClient.post('/push/unsubscribe', { endpoint }, getAuthHeaders());

export const sendTestPush = (payload = {}) =>
  apiClient.post('/push/test', payload, getAuthHeaders());

export const getAndroidPushStatus = () =>
  apiClient.get('/push/android/status', getAuthHeaders()).then((res) => res.data);

export const unregisterAndroidPush = (token) =>
  apiClient.post('/push/android/unregister', { token }, getAuthHeaders());

// --- CARD UPLOAD ---
export const uploadPkpassFile = (file) => {
  const formData = new FormData();
  formData.append('file', file);
  return apiClient.post('/users/me/card', formData, getAuthHeaders());
};

// --- ADMIN ALL PURCHASES ---
export const getAllPurchases = (type = null, statusFilter = null, page = 1, perPage = 50) => {
  const params = { page, per_page: perPage };
  if (type) params.type = type;
  if (statusFilter) params.status = statusFilter;
  return apiClient.get('/admin/purchases/all', { ...getAuthHeaders(), params });
};

// --- NEW YEAR EVENT ---
export const getNyState = (params = {}) =>
  apiClient.get('/ny/state', { ...getAuthHeaders(), params });

export const uploadNyPhoto = (file) => {
  const formData = new FormData();
  formData.append('file', file);
  return apiClient.post('/ny/photo', formData, {
    headers: { ...getAuthHeaders().headers },
    timeout: 60000,
  });
};

export const reserveNyGift = () => apiClient.post('/ny/gift/reserve', {}, getAuthHeaders());

export const openNyGift = () => apiClient.post('/ny/gift/open', {}, getAuthHeaders());

export const getNyGift = () => apiClient.get('/ny/gift', getAuthHeaders());

export const getNyWall = ({ cursor = 0, limit = 48, seed } = {}) =>
  apiClient.get('/ny/wall', {
    ...getAuthHeaders(),
    params: { cursor, limit, ...(seed ? { seed } : {}) },
  });

/**
 * Скачивает защищённый media-путь с auth-заголовками и отдаёт blob URL.
 *
 * @param {string} path
 * @returns {Promise<string>}
 */
export async function fetchAuthedMediaUrl(path) {
  const response = await apiClient.get(path, {
    ...getAuthHeaders(),
    responseType: 'blob',
  });
  return URL.createObjectURL(response.data);
}

export const getAdminNySettings = () => apiClient.get('/admin/ny/settings', getAuthHeaders());

export const patchAdminNySettings = (payload) =>
  apiClient.patch('/admin/ny/settings', payload, getAuthHeaders());

export const forceEndAdminNyEvent = () =>
  apiClient.post('/admin/ny/settings/force-end', {}, getAuthHeaders());

export const uploadAdminNyCertificates = ({ files, linksJson, linksCsv, comment }) => {
  const formData = new FormData();
  (files || []).forEach((file) => formData.append('files', file));
  formData.append('links_json', JSON.stringify(linksJson || {}));
  if (linksCsv) {
    formData.append('links_csv', linksCsv);
  }
  if (comment) {
    formData.append('comment', comment);
  }
  // Не задаём Content-Type вручную — axios сам поставит multipart boundary.
  return apiClient.post('/admin/ny/certificates/upload', formData, {
    headers: { ...getAuthHeaders().headers },
    timeout: 300000,
  });
};

export const getAdminNyCertificates = (params = {}) =>
  apiClient.get('/admin/ny/certificates', { ...getAuthHeaders(), params });

export const patchAdminNyCertificate = (id, payload) =>
  apiClient.patch(`/admin/ny/certificates/${id}`, payload, getAuthHeaders());

export const deleteAdminNyCertificate = (id) =>
  apiClient.delete(`/admin/ny/certificates/${id}`, getAuthHeaders());

export const getAdminNyStats = () => apiClient.get('/admin/ny/stats', getAuthHeaders());

export const exportAdminNyStatsCsv = () =>
  apiClient.get('/admin/ny/stats/export.csv', {
    ...getAuthHeaders(),
    responseType: 'blob',
  });

export const getAdminNyPhotos = () => apiClient.get('/admin/ny/photos', getAuthHeaders());

export const patchAdminNyPhoto = (userId, visible) =>
  apiClient.patch(`/admin/ny/photos/${userId}`, { visible }, getAuthHeaders());

export const resetAdminNyParticipant = (userId) =>
  apiClient.post(`/admin/ny/photos/${userId}/reset`, {}, getAuthHeaders());

export const getAdminNyEligible = () => apiClient.get('/admin/ny/eligible', getAuthHeaders());

export const addAdminNyEligible = (userId) =>
  apiClient.post('/admin/ny/eligible', { user_id: userId }, getAuthHeaders());

export const removeAdminNyEligible = (userId) =>
  apiClient.delete(`/admin/ny/eligible/${userId}`, getAuthHeaders());
