// frontend/src/pages/ProfilePage.jsx

import React, { useState, useEffect, useMemo } from 'react';
import styles from './ProfilePage.module.css';
import { FaCog, FaPencilAlt, FaBell } from 'react-icons/fa';
import PageLayout from '../components/PageLayout';
import { ProfileFavoritesStrip } from '../components/ProfileFavoritesStrip';
import { ProfilePurchasesStrip } from '../components/ProfilePurchasesStrip';
import { formatDateForDisplay } from '../utils/dateFormatter';
import { getNyState, getUnreadNotificationCount } from '../api';
import { canShowReferralEntry } from '../pwa/referralCampaign.js';

function ProfilePage({ user, telegramPhotoUrl, onNavigate, onPurchaseSuccess, referral = null }) {
  const [unreadCount, setUnreadCount] = useState(0);
  const [showNyEntry, setShowNyEntry] = useState(false);
  const showReferralBanner = useMemo(
    () => canShowReferralEntry(referral),
    [referral],
  );

  useEffect(() => {
    if (!user) return;
    getUnreadNotificationCount()
      .then(res => setUnreadCount(res.data.unread_count || 0))
      .catch(() => {});
  }, [user]);

  useEffect(() => {
    if (!user?.id) {
      setShowNyEntry(false);
      return undefined;
    }
    let cancelled = false;
    void getNyState()
      .then((response) => {
        if (!cancelled) {
          setShowNyEntry(Boolean(response.data?.profile_entry_visible));
        }
      })
      .catch(() => {
        if (!cancelled) {
          setShowNyEntry(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [user?.id]);

  // --- 1. ГЛАВНОЕ ИСПРАВЛЕНИЕ: Добавляем проверку на наличие user ---
  if (!user) {
    return (
      <PageLayout title="Профиль">
        <div>Загрузка данных пользователя...</div>
      </PageLayout>
    );
  }

  // Теперь, когда мы уверены, что user существует, можно форматировать дату
  const displayDateOfBirth = formatDateForDisplay(user.date_of_birth);
  const fp = user.fair_play;
  const hasLimit = fp?.limit_until && new Date(fp.limit_until) > new Date();

  function formatMskDateTime(iso) {
    if (!iso) return '—';
    return new Date(iso).toLocaleString('ru-RU', { timeZone: 'Europe/Moscow' });
  }

  return (
    <PageLayout title="Профиль">
      <div className={styles.settingsIconContainer}>
        <button onClick={() => onNavigate('settings')} className={styles.settingsButton}>
          <FaCog size={22} />
        </button>
      </div>

      <div className={styles.profileHeader}>
        {telegramPhotoUrl && <img src={telegramPhotoUrl} alt="User" className={styles.profilePhoto} />}
        <div className={styles.profileNameContainer}> 
            <div className={styles.profileName}>{user.first_name} {user.last_name}</div>
            <button onClick={() => onNavigate('edit_profile')} className={styles.editButton}>
                <FaPencilAlt size={16} />
            </button>
        </div>
        <div className={styles.profilePosition}>{user.position}</div>
      </div>

      {showReferralBanner && (
        <button
          type="button"
          className={styles.referralBanner}
          onClick={() => onNavigate('referral')}
        >
          <span className={styles.referralBannerTitle}>Получи бонусы за коллегу</span>
          <span className={styles.referralBannerText}>
            Пригласи по ссылке — и вы оба получите спасибки
          </span>
        </button>
      )}

      {showNyEntry ? (
        <button
          type="button"
          className={styles.referralBanner}
          onClick={() => {
            window.__nyOpenGift = true;
            onNavigate('ny_gift');
          }}
        >
          <span className={styles.referralBannerTitle}>🎁 Мои подарки</span>
          <span className={styles.referralBannerText}>
            Новогодняя ёлка и сертификат
          </span>
        </button>
      ) : null}

      {/* --- 2. ИСПРАВЛЕНИЕ ВЕРСТКИ: Все <p> теперь внутри .card --- */}
      {hasLimit && (
        <div className={styles.fairPlayNotice}>
          <strong>Ограничение на отправку спасибок</strong>
          <p>
            {fp.limit_cap} спасибо{fp.limit_mode === 'weekly' ? ' в неделю' : ' в день'}
            {' '}до {formatMskDateTime(fp.limit_until)} (МСК).
          </p>
          {fp.limit_reason && <p className={styles.fairPlayReason}>{fp.limit_reason}</p>}
          {fp.strike_reset_at && (
            <p className={styles.fairPlaySub}>
              Сброс счётчика нарушений: {formatMskDateTime(fp.strike_reset_at)}
            </p>
          )}
        </div>
      )}

      {!hasLimit && fp?.suspicious_active && (
        <div className={styles.fairPlayNoticeWarning}>
          Замечена подозрительная активность. Будьте внимательны при отправке спасибок.
        </div>
      )}

      <div className={styles.card}>
        <p className={styles.infoItem}>
          <span className={styles.label}>Подразделение:</span>
          {user.department}
        </p>
        <p className={styles.infoItem}>
          <span className={styles.label}>Телефон:</span>
          {user.phone_number || 'Не указан'}
        </p>
        <p className={styles.infoItem}>
          <span className={styles.label}>Дата рождения:</span>
          {/* Используем новое имя переменной */}
          {displayDateOfBirth || 'Не указана'}
        </p>
        <p className={styles.infoItem}>
          <span className={styles.label}>Накоплено:</span>
          {user.balance} спасибок
        </p>
        <p className={styles.infoItem}><span className={styles.label}>Билеты для рулетки:</span> {user.tickets} шт.</p>
        <p className={styles.infoItem}><span className={styles.label}>Части билетов:</span> {user.ticket_parts} / 4</p>
      </div>

      <ProfileFavoritesStrip user={user} onPurchaseSuccess={onPurchaseSuccess} />
      <ProfilePurchasesStrip />

      <div className={styles.actionsGrid}>
        <button onClick={() => onNavigate('history')} className={styles.actionButton}>История транзакций</button>
        <button onClick={() => onNavigate('notifications')} className={styles.actionButton} style={{ position: 'relative' }}>
          <FaBell style={{ marginRight: '8px' }} />
          Уведомления
          {unreadCount > 0 && (
            <span style={{
              position: 'absolute', top: '6px', right: '10px',
              background: '#e74c3c', color: '#fff', borderRadius: '50%',
              minWidth: '20px', height: '20px', display: 'flex',
              alignItems: 'center', justifyContent: 'center',
              fontSize: '11px', fontWeight: 'bold',
            }}>{unreadCount}</span>
          )}
        </button>
      </div>
    </PageLayout>
  );
}

export default ProfilePage;
