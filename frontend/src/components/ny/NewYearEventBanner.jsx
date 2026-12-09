import React from 'react';
import styles from './NewYearEventBanner.module.css';

/**
 * Баннер новогоднего ивента на главном экране.
 *
 * @param {{ subtitle: string, onClick: () => void }} props
 */
function NewYearEventBanner({ subtitle, onClick }) {
  return (
    <button type="button" className={styles.ny} onClick={onClick} aria-label="Новогодняя ёлка">
      <svg className={styles.giftSvg} viewBox="0 0 70 70" aria-hidden="true">
        <ellipse cx="35" cy="60" rx="22" ry="5" fill="#0004" />
        <path d="M35 8L52 38H18Z" fill="#1f8f4e" />
        <path d="M35 18L56 48H14Z" fill="#187a40" />
        <path d="M35 28L60 58H10Z" fill="#0f5d33" />
        <rect x="31" y="56" width="8" height="8" rx="1" fill="#6b4226" />
        <circle cx="28" cy="34" r="3" fill="#ff5a5a" />
        <circle cx="42" cy="42" r="3" fill="#ffd86b" />
        <circle cx="33" cy="48" r="2.5" fill="#6ec6ff" />
        <path d="M35 6l2 4h4l-3 3 1 4-4-2-4 2 1-4-3-3h4z" fill="#ffd86b" />
      </svg>
      <i className={styles.star} style={{ right: 18, top: 10 }}>
        ✦
      </i>
      <i className={styles.star} style={{ right: 60, bottom: 10, animationDelay: '.7s' }}>
        ✦
      </i>
      <i className={styles.star} style={{ right: 110, top: 14, animationDelay: '1.2s' }}>
        ❄
      </i>
      <b>Новогодняя ёлка</b>
      <em>{subtitle || 'Укрась ёлку и открой подарок'}</em>
    </button>
  );
}

export default NewYearEventBanner;
