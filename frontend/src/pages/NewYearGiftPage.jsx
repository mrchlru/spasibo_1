import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import styles from './NewYearGiftPage.module.css';
import {
  fetchAuthedMediaUrl,
  getNyGift,
  getNyState,
  openNyGift,
} from '../api';
import { openExternalLink } from '../utils/openExternalLink';
import { useModalAlert } from '../contexts/ModalAlertContext';

const ORNAMENTS_REQUIRED = 4;
const STAGE_W = 320;
const STAGE_H = 400;
const TRAY_X = [55, 128, 192, 265];
const SLOT_XY = [
  [160, 114],
  [118, 196],
  [205, 202],
  [160, 276],
];

/**
 * Подгоняет сцену ёлки под доступную область, сохраняя пропорции 320×400.
 *
 * @param {number} width
 * @param {number} height
 * @returns {{ width: number, height: number }}
 */
function fitStageSize(width, height) {
  const safeW = Math.max(1, width);
  const safeH = Math.max(1, height);
  const scale = Math.min(1, safeW / STAGE_W, safeH / STAGE_H);
  return {
    width: STAGE_W * scale,
    height: STAGE_H * scale,
  };
}

/**
 * Склонение «шарик/шарика/шариков».
 *
 * @param {number} n
 * @returns {string}
 */
function pluralBall(n) {
  const abs = Math.abs(n) % 100;
  const last = abs % 10;
  if (abs > 10 && abs < 20) return 'шариков';
  if (last === 1) return 'шарик';
  if (last >= 2 && last <= 4) return 'шарика';
  return 'шариков';
}

/**
 * Приводит detail API к строке для UI.
 *
 * @param {unknown} detail
 * @param {string} fallback
 * @returns {string}
 */
function detailToMessage(detail, fallback) {
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (detail && typeof detail === 'object') {
    if (typeof detail.message === 'string' && detail.message.trim()) return detail.message;
    if (typeof detail.detail === 'string' && detail.detail.trim()) return detail.detail;
  }
  return fallback;
}

/**
 * SVG-путь звезды.
 *
 * @param {number} cx
 * @param {number} cy
 * @param {number} R
 * @param {number} r
 * @returns {string}
 */
function starPath(cx, cy, R, r) {
  let d = '';
  for (let i = 0; i < 10; i += 1) {
    const a = -Math.PI / 2 + i * (Math.PI / 5);
    const q = i % 2 ? r : R;
    d += `${i ? 'L' : 'M'}${(cx + Math.cos(a) * q).toFixed(1)} ${(cy + Math.sin(a) * q).toFixed(1)}`;
  }
  return `${d}Z`;
}

/**
 * Радиальный градиент для шариков.
 *
 * @param {string} id
 * @param {string} c1
 * @param {string} c2
 * @returns {string}
 */
function radialGradient(id, c1, c2) {
  return `<radialGradient id="${id}" cx=".35" cy=".3" r=".8"><stop offset="0" stop-color="${c1}"/><stop offset="1" stop-color="${c2}"/></radialGradient>`;
}

/**
 * Точка на квадратичной кривой Безье.
 *
 * @param {number[]} g
 * @param {number} t
 * @returns {[number, number]}
 */
function bezierPoint(g, t) {
  const u = 1 - t;
  return [u * u * g[0] + 2 * u * t * g[2] + t * t * g[4], u * u * g[1] + 2 * u * t * g[3] + t * t * g[5]];
}

/**
 * Markup SVG фона (ночное небо).
 *
 * @returns {string}
 */
function buildBackgroundMarkup() {
  let markup =
    '<defs><linearGradient id="ny-sky" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#050f2e"/><stop offset=".55" stop-color="#17406a"/><stop offset=".8" stop-color="#3a7c8c"/></linearGradient><linearGradient id="ny-gr" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#f5faff"/><stop offset="1" stop-color="#a9c6e3"/></linearGradient><radialGradient id="ny-mn"><stop offset="0" stop-color="#fffbe6"/><stop offset="1" stop-color="#fffbe600"/></radialGradient><filter id="ny-bl"><feGaussianBlur stdDeviation="18"/></filter></defs><rect width="400" height="820" fill="url(#ny-sky)"/>';
  markup +=
    '<ellipse cx="230" cy="250" rx="170" ry="34" fill="#46ffb0" opacity=".28" filter="url(#ny-bl)" transform="rotate(-8 230 250)"/><ellipse cx="150" cy="300" rx="150" ry="24" fill="#8f7bff" opacity=".25" filter="url(#ny-bl)" transform="rotate(6 150 300)"/>';
  for (let i = 0; i < 70; i += 1) {
    const x = (i * 97) % 400;
    const y = (i * 53) % 480;
    markup += `<circle class="${styles.lt}" cx="${x}" cy="${y}" r="${i % 7 ? 0.8 : 1.5}" fill="#fff" style="animation-delay:${(i % 9) * 0.4}s"/>`;
  }
  markup +=
    '<circle cx="78" cy="140" r="60" fill="url(#ny-mn)" opacity=".5"/><circle cx="78" cy="140" r="26" fill="#fffbe6"/><circle cx="70" cy="132" r="5" fill="#e6dfb8" opacity=".6"/><circle cx="87" cy="148" r="7" fill="#e6dfb8" opacity=".5"/>';
  const mountain = (cx, top, w, h, fill, cap) => {
    const base = 660;
    const k = (y) => ((y - top) / (base - top)) * (w / 2);
    return `<polygon points="${cx - w / 2},${base} ${cx},${top} ${cx + w / 2},${base}" fill="${fill}"/><polygon points="${cx},${top} ${cx - k(top + h * 0.24)},${top + h * 0.24} ${cx - w * 0.07},${top + h * 0.18} ${cx - w * 0.02},${top + h * 0.3} ${cx + w * 0.07},${top + h * 0.19} ${cx + k(top + h * 0.24)},${top + h * 0.24}" fill="${cap}"/>`;
  };
  markup +=
    mountain(60, 470, 260, 190, '#2b5679', '#e9f3ff') +
    mountain(250, 440, 300, 220, '#2e5c80', '#f2f8ff') +
    mountain(390, 500, 220, 160, '#2a5273', '#e3eef9') +
    mountain(150, 540, 260, 120, '#173c57', '#dbe9f7') +
    mountain(330, 545, 240, 115, '#16364e', '#d3e3f3');
  for (let i = 0; i < 14; i += 1) {
    const x = i * 31 + 6;
    const h = 26 + ((i * 7) % 20);
    markup += `<polygon points="${x},650 ${x + 10},${650 - h} ${x + 20},650" fill="#0c3a2c"/><polygon points="${x + 10},${650 - h} ${x + 14},${650 - h + 10} ${x + 6},${650 - h + 10}" fill="#e9f3ff"/>`;
  }
  markup +=
    '<path d="M0 640Q100 612 210 632T400 624V820H0Z" fill="url(#ny-gr)"/><path d="M0 700Q120 672 250 700T400 690V820H0Z" fill="#fff" opacity=".7"/>';
  return markup;
}

/**
 * Markup SVG ёлки.
 *
 * @returns {string}
 */
function buildTreeMarkup() {
  const tiers = [
    'M160 28L210 135Q192 148 176 138Q160 150 144 138Q128 148 110 135Z',
    'M160 78L238 218Q214 234 196 222Q178 236 160 224Q142 236 124 222Q106 234 82 218Z',
    'M160 128L268 312Q238 330 214 316Q187 332 160 318Q133 332 106 316Q82 330 52 312Z',
  ];
  const garlands = [
    [135, 85, 160, 98, 185, 85],
    [118, 122, 160, 152, 202, 122],
    [92, 205, 160, 238, 228, 205],
    [68, 292, 160, 336, 252, 292],
  ];
  const lightColors = ['#ff4d4d', '#ffe066', '#4dd2ff', '#7dff8a', '#ff8ce0'];
  let markup =
    '<defs>' +
    radialGradient('ny-g1', '#ff8a8a', '#a81f2b') +
    radialGradient('ny-g2', '#8fd0ff', '#1f4fb0') +
    radialGradient('ny-g4', '#d9a8ff', '#5a2aa8') +
    '<linearGradient id="ny-gd" x1="0" x2="1" y1="0" y2="1"><stop offset="0" stop-color="#fff0a0"/><stop offset=".5" stop-color="#ffc83d"/><stop offset="1" stop-color="#c98712"/></linearGradient><linearGradient id="ny-tg" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#2fae5c"/><stop offset="1" stop-color="#0f5d33"/></linearGradient><filter id="ny-gl"><feGaussianBlur stdDeviation="3"/></filter></defs>';
  markup +=
    '<ellipse cx="160" cy="340" rx="125" ry="14" fill="#5b7fa8" opacity=".35"/><rect x="143" y="305" width="34" height="34" rx="4" fill="#6b4226"/>';
  markup += tiers.map((d) => `<path d="${d}" fill="url(#ny-tg)" stroke="#0b4a28" stroke-width="1.5"/>`).join('');
  markup += tiers
    .map((d, i) =>
      [0, 1, 2]
        .map(
          (k) =>
            `<path d="M${160 - (i + 1) * 14 - k * 14} ${[80, 150, 230][i] + k * 14}Q160 ${[96, 166, 246][i] + k * 14} ${160 + (i + 1) * 14 + k * 14} ${[80, 150, 230][i] + k * 14}" stroke="#0b4a28" stroke-width="2" fill="none" opacity=".25"/>`,
        )
        .join(''),
    )
    .join('');
  markup += garlands
    .map(
      (g) =>
        `<path d="M${g[0]} ${g[1]}Q${g[2]} ${g[3]} ${g[4]} ${g[5]}" stroke="#ffd86b" stroke-width="6" stroke-dasharray="1.5 3" stroke-linecap="round" fill="none"/><path d="M${g[0]} ${g[1] + 6}Q${g[2]} ${g[3] + 6} ${g[4]} ${g[5] + 6}" stroke="#e8f1ff" stroke-width="4" stroke-dasharray="1 3" stroke-linecap="round" fill="none" opacity=".9"/><path d="M${g[0]} ${g[1] - 3}Q${g[2]} ${g[3] - 3} ${g[4]} ${g[5] - 3}" stroke="#2a2a2a" stroke-width="1" fill="none"/>`,
    )
    .join('');
  markup += garlands
    .map((g, gi) => {
      const n = 7 + gi * 2;
      return Array.from({ length: n }, (_, i) => {
        const p = bezierPoint(g, (i + 0.5) / n);
        const c = lightColors[(i + gi) % 5];
        return `<circle class="${styles.lt}" cx="${p[0]}" cy="${p[1] - 3}" r="7" fill="${c}" opacity=".35" style="animation-delay:${(i % 5) * 0.3}s"/><circle class="${styles.lt}" cx="${p[0]}" cy="${p[1] - 3}" r="3.4" fill="${c}" style="animation-delay:${(i % 5) * 0.3}s"/>`;
      }).join('');
    })
    .join('');
  markup +=
    '<rect x="100" y="314" width="34" height="26" rx="2" fill="#d83a3a"/><rect x="114" y="314" width="6" height="26" fill="#ffd86b"/><path d="M117 314c-10-10-12 0 0 0c12 0 10-10 0 0" fill="#ffd86b"/><rect x="188" y="320" width="30" height="20" rx="2" fill="#3f8cff"/><rect x="201" y="320" width="5" height="20" fill="#fff"/><path d="M203 320c-8-9-10 0 0 0c10 0 8-9 0 0" fill="#fff"/>';
  markup += `<g filter="url(#ny-gl)" opacity=".8"><path d="${starPath(160, 18, 18, 8)}" fill="#ffe066"/></g><path d="${starPath(160, 18, 16, 7)}" fill="url(#ny-gd)" stroke="#fff3b0" stroke-width="1"/>`;
  return markup;
}

/**
 * Markup одного шарика.
 *
 * @param {number} index
 * @returns {string}
 */
function buildOrnamentMarkup(index) {
  const cap =
    '<rect x="23" y="8" width="10" height="9" rx="2" fill="url(#ny-gd)"/><path d="M24 9c0-8 8-8 8 0" fill="none" stroke="#d9981a" stroke-width="1.6"/>';
  const highlight =
    '<ellipse cx="20" cy="27" rx="5" ry="8" fill="#fff" opacity=".4" transform="rotate(25 20 27)"/>';
  const variants = [
    `<svg viewBox="0 0 56 64">${cap}<circle cx="28" cy="40" r="22" fill="url(#ny-g1)"/><path d="M8 34Q28 44 48 34M7 44Q28 54 49 44" stroke="#fff" stroke-width="4" fill="none" opacity=".9"/><path d="M10 28Q28 36 46 28" stroke="#ffd86b" stroke-width="2.5" fill="none"/>${highlight}</svg>`,
    `<svg viewBox="0 0 56 64">${cap}<circle cx="28" cy="40" r="22" fill="url(#ny-g2)"/>${[
      [28, 26],
      [16, 36],
      [40, 36],
      [28, 46],
      [20, 52],
      [36, 52],
    ]
      .map((p) => `<circle cx="${p[0]}" cy="${p[1]}" r="3.2" fill="#ffe28a"/>`)
      .join('')}<path d="M28 33v14M21 40h14M23 35l10 10M33 35L23 45" stroke="#fff" stroke-width="1.6" opacity=".9"/>${highlight}</svg>`,
    `<svg viewBox="0 0 56 64">${cap}<path d="M28 20C12 30 6 48 16 57Q28 65 40 57C50 48 44 30 28 20Z" fill="url(#ny-gd)"/><path d="M11 46Q28 55 45 46" stroke="#d83a3a" stroke-width="5" fill="none"/><path d="M13 38Q28 46 43 38" stroke="#fff" stroke-width="2" fill="none" opacity=".8"/><ellipse cx="21" cy="36" rx="3.5" ry="7" fill="#fff" opacity=".5" transform="rotate(20 21 36)"/></svg>`,
    `<svg viewBox="0 0 56 64">${cap}<circle cx="28" cy="40" r="22" fill="url(#ny-g4)"/><path d="${starPath(28, 40, 12, 5)}" fill="url(#ny-gd)" stroke="#fff" stroke-width=".8"/><circle cx="28" cy="18" r="1" fill="#fff"/>${highlight}</svg>`,
  ];
  return variants[index % variants.length];
}

/**
 * Экран новогодней ёлки: повесь шарики → открой подарок.
 *
 * @param {{ onBack: () => void, initialOpenGift?: boolean }} props
 */
function NewYearGiftPage({ onBack, initialOpenGift = false }) {
  const { showAlert } = useModalAlert();
  const reduceMotion = useMemo(
    () => window.matchMedia('(prefers-reduced-motion: reduce)').matches,
    [],
  );

  const [loading, setLoading] = useState(true);
  const [eventOpen, setEventOpen] = useState(true);
  const [eventEnded, setEventEnded] = useState(false);
  const [accessDenied, setAccessDenied] = useState(false);
  const [previewOnly, setPreviewOnly] = useState(false);
  const [phase, setPhase] = useState('hang');
  const [hung, setHung] = useState(0);
  const [hungFlags, setHungFlags] = useState([false, false, false, false]);
  const [pickedIndex, setPickedIndex] = useState(null);
  const [hint, setHint] = useState(
    'Хо-хо-хо! Нажми на шарик, чтобы повесить его на ёлку. Осталось повесить: 4 шарика',
  );
  const [gift, setGift] = useState(null);
  const [giftImageUrl, setGiftImageUrl] = useState('');
  const [showCert, setShowCert] = useState(false);
  const [opening, setOpening] = useState(false);
  const [errorCard, setErrorCard] = useState(null);
  const [noStock, setNoStock] = useState(false);

  const canvasRef = useRef(null);
  const stageRef = useRef(null);
  const playAreaRef = useRef(null);
  const particlesRef = useRef([]);
  const snowRef = useRef([]);
  const blobUrlsRef = useRef([]);
  const lockRef = useRef(false);
  const [stageSize, setStageSize] = useState(() =>
    fitStageSize(
      typeof window === 'undefined' ? STAGE_W : window.innerWidth - 16,
      typeof window === 'undefined' ? STAGE_H : Math.max(160, window.innerHeight - 220),
    ),
  );

  const bgMarkup = useMemo(() => buildBackgroundMarkup(), []);
  const treeMarkup = useMemo(() => buildTreeMarkup(), []);

  useLayoutEffect(() => {
    const area = playAreaRef.current;
    if (!area) return undefined;

    const update = () => {
      const rect = area.getBoundingClientRect();
      if (rect.width < 40 || rect.height < 40) return;
      const next = fitStageSize(rect.width - 16, rect.height - 4);
      setStageSize((prev) => (
        Math.abs(prev.width - next.width) < 0.5 && Math.abs(prev.height - next.height) < 0.5
          ? prev
          : next
      ));
    };

    update();
    const observer = new ResizeObserver(update);
    observer.observe(area);
    window.addEventListener('resize', update);
    window.visualViewport?.addEventListener('resize', update);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', update);
      window.visualViewport?.removeEventListener('resize', update);
    };
  }, [phase]);

  const rememberBlob = useCallback((url) => {
    if (url) blobUrlsRef.current.push(url);
    return url;
  }, []);

  useEffect(() => {
    return () => {
      blobUrlsRef.current.forEach((url) => URL.revokeObjectURL(url));
      blobUrlsRef.current = [];
    };
  }, []);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;
    const ctx = canvas.getContext('2d');
    if (!ctx) return undefined;
    let width = 0;
    let height = 0;
    let raf = 0;
    snowRef.current = Array.from({ length: reduceMotion ? 0 : 40 }, () => ({
      x: Math.random(),
      y: Math.random(),
      r: 1 + Math.random() * 2.2,
      v: 0.3 + Math.random() * 0.7,
      p: Math.random() * 6,
    }));
    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = rect.width;
      height = rect.height;
      canvas.width = width * dpr;
      canvas.height = height * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    const observer = new ResizeObserver(resize);
    observer.observe(canvas);
    resize();
    function tick() {
      ctx.clearRect(0, 0, width, height);
      ctx.fillStyle = '#fff';
      ctx.globalAlpha = 0.75;
      snowRef.current.forEach((flake) => {
        flake.y += (flake.v / Math.max(height, 1)) * 1.2;
        flake.p += 0.02;
        flake.x += Math.sin(flake.p) * 0.0008;
        if (flake.y > 1.01) {
          flake.y = -0.01;
          flake.x = Math.random();
        }
        ctx.beginPath();
        ctx.arc(flake.x * width, flake.y * height, flake.r, 0, 6.3);
        ctx.fill();
      });
      particlesRef.current.forEach((p) => {
        p.vy += 0.22;
        p.x += p.vx;
        p.y += p.vy;
        p.vx *= 0.985;
        p.l -= 0.012;
        p.r += 0.2;
        ctx.globalAlpha = Math.max(p.l, 0);
        ctx.fillStyle = p.c;
        ctx.save();
        ctx.translate(p.x, p.y);
        ctx.rotate(p.r);
        ctx.fillRect(-3, -2, 6, 4);
        ctx.restore();
      });
      particlesRef.current = particlesRef.current.filter((p) => p.l > 0);
      raf = requestAnimationFrame(tick);
    }
    raf = requestAnimationFrame(tick);
    return () => {
      observer.disconnect();
      cancelAnimationFrame(raf);
    };
  }, [reduceMotion]);

  /**
   * Взрыв конфетти вокруг точки на stage.
   *
   * @param {number} n
   * @param {number} x
   * @param {number} y
   */
  function burst(n, x, y) {
    const cols = ['#ffd86b', '#ff5a5a', '#7be08a', '#fff', '#6ec6ff'];
    for (let i = 0; i < n; i += 1) {
      const a = Math.random() * 6.28;
      const s = 3 + Math.random() * 8;
      particlesRef.current.push({
        x,
        y,
        vx: Math.cos(a) * s,
        vy: Math.sin(a) * s - 4,
        l: 1,
        c: cols[i % 5],
        r: Math.random() * 6,
      });
    }
  }

  /**
   * Восстанавливает уже полученный подарок.
   *
   * @param {object} giftData
   * @param {string} [imageUrl]
   */
  function restoreOpened(giftData, imageUrl = '') {
    setGift(giftData);
    if (imageUrl) setGiftImageUrl(imageUrl);
    setHung(ORNAMENTS_REQUIRED);
    setHungFlags([true, true, true, true]);
    setPhase('gift_opened');
    setHint(`Ты уже получил свой подарок${giftData?.nominal ? `: ${giftData.nominal}` : ''}. Он сохранён в профиле!`);
  }

  /**
   * Legacy gift_reserved: сразу в pick без повторного hang.
   *
   * @param {object} [giftData]
   * @param {string} [imageUrl]
   */
  function restoreReservedPick(giftData, imageUrl = '') {
    if (giftData) setGift(giftData);
    if (imageUrl) setGiftImageUrl(imageUrl);
    setHung(ORNAMENTS_REQUIRED);
    setHungFlags([true, true, true, true]);
    setPhase('pick');
    setHint('Красота! Теперь нажми на любой шарик — внутри подарок!');
  }

  useEffect(() => {
    let cancelled = false;
    async function boot() {
      setLoading(true);
      try {
        const stateRes = await getNyState({ track_open: true });
        if (cancelled) return;
        const data = stateRes.data || {};
        setEventOpen(Boolean(data.is_active));
        setEventEnded(Boolean(data.event_ended));
        if (data.access_denied) {
          setAccessDenied(true);
          setPreviewOnly(false);
          setHint('Ивент доступен только участникам');
          return;
        }
        setAccessDenied(false);
        setPreviewOnly(Boolean(data.can_preview) && !data.can_participate);
        const userState = data.user_state;

        if (userState === 'gift_opened') {
          try {
            const giftRes = await getNyGift();
            if (cancelled) return;
            let imageUrl = '';
            try {
              imageUrl = rememberBlob(await fetchAuthedMediaUrl('/ny/gift/image'));
            } catch {
              imageUrl = '';
            }
            restoreOpened(giftRes.data, imageUrl);
            if (initialOpenGift) setShowCert(true);
          } catch {
            if (!data.is_active && data.event_ended) {
              setHint('Акция завершена');
            }
          }
        } else if (userState === 'gift_reserved') {
          // Старые резервы: финализируем через open или даём выбрать шарик.
          try {
            if (!data.is_active) {
              const openRes = await openNyGift();
              if (cancelled) return;
              let imageUrl = '';
              try {
                imageUrl = rememberBlob(await fetchAuthedMediaUrl('/ny/gift/image'));
              } catch {
                imageUrl = '';
              }
              restoreOpened(openRes.data, imageUrl);
              if (initialOpenGift) setShowCert(true);
            } else {
              let giftData = null;
              let imageUrl = '';
              try {
                const giftRes = await getNyGift();
                giftData = giftRes.data;
                imageUrl = rememberBlob(await fetchAuthedMediaUrl('/ny/gift/image'));
              } catch {
                /* pick всё равно доступен — open сделает claim/finalize */
              }
              if (cancelled) return;
              restoreReservedPick(giftData, imageUrl);
            }
          } catch {
            if (!data.is_active) {
              setHint(data.event_ended ? 'Акция завершена' : 'Ивент пока недоступен');
            } else {
              restoreReservedPick();
            }
          }
        } else if (!data.is_active) {
          setHint(data.event_ended ? 'Акция завершена' : 'Ивент пока недоступен');
        } else {
          setPhase('hang');
          setHint(
            'Хо-хо-хо! Нажми на шарик, чтобы повесить его на ёлку. Осталось повесить: 4 шарика',
          );
        }
      } catch {
        if (!cancelled) showAlert('Не удалось загрузить ивент', 'error');
      } finally {
        if (!cancelled) setLoading(false);
        window.__nyOpenGift = false;
      }
    }
    void boot();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /**
   * Показ карточки сертификата.
   *
   * @param {object} giftData
   * @param {string} [imageUrl]
   */
  function revealGiftCard(giftData, imageUrl) {
    setGift(giftData);
    if (imageUrl) setGiftImageUrl(imageUrl);
    setTimeout(() => {
      setShowCert(true);
      setPhase('gift_opened');
      setHint('Это твой подарок! Он сохранён в профиле');
    }, 650);
  }

  /**
   * Открытие выбранного шарика → выдача сертификата.
   *
   * @param {number} index
   */
  /**
   * Возвращает шарик в видимое состояние после ошибки open.
   *
   * @param {number} index
   */
  function resetBallVisual(index) {
    const stage = stageRef.current;
    const ballEl = stage?.querySelector(`[data-ball="${index}"]`);
    if (!ballEl) return;
    ballEl.getAnimations?.().forEach((animation) => animation.cancel());
    ballEl.style.opacity = '1';
    ballEl.style.transform = '';
  }

  /**
   * Открытие выбранного шарика → единственный claim/open.
   *
   * @param {number} index
   */
  async function openBall(index) {
    if (lockRef.current || opening) return;
    lockRef.current = true;
    setOpening(true);
    setErrorCard(null);
    setPickedIndex(index);
    setPhase('opening');
    setHint('Ура! Шарик открывается…');

    const stage = stageRef.current;
    const canvas = canvasRef.current;
    const ballEl = stage?.querySelector(`[data-ball="${index}"]`);
    if (ballEl && canvas) {
      const br = ballEl.getBoundingClientRect();
      const cr = canvas.getBoundingClientRect();
      burst(90, br.left - cr.left + br.width / 2, br.top - cr.top + br.height / 2);
      if (!reduceMotion) {
        ballEl.animate(
          [{ transform: 'scale(1)' }, { transform: 'scale(1.5)' }, { transform: 'scale(0)', opacity: 0 }],
          { duration: 600, fill: 'forwards', easing: 'ease-in' },
        );
      }
    }

    try {
      const openRes = await openNyGift();
      const giftData = openRes?.data;
      if (!giftData) {
        throw new Error('empty_gift');
      }
      let imageUrl = '';
      try {
        imageUrl = rememberBlob(await fetchAuthedMediaUrl('/ny/gift/image'));
      } catch {
        imageUrl = '';
      }
      revealGiftCard(giftData, imageUrl);
    } catch (error) {
      resetBallVisual(index);
      setPickedIndex(null);
      const detail = error.response?.data?.detail;
      const code = detail?.code || (typeof detail === 'object' ? detail.code : null);
      if (error.response?.status === 409 && (code === 'NO_STOCK' || String(detail).includes('закончились'))) {
        setNoStock(true);
        setPhase('done');
        setHint('Подарки закончились. Спасибо за участие!');
      } else {
        setErrorCard({
          message: detailToMessage(detail, 'Не удалось открыть подарок. Попробуй ещё раз.'),
          retry: () => {
            setErrorCard(null);
            setPhase('pick');
            setHint('Красота! Теперь нажми на любой шарик — внутри подарок!');
            lockRef.current = false;
          },
        });
        setPhase('pick');
      }
    } finally {
      setOpening(false);
      lockRef.current = false;
    }
  }

  /**
   * Тап по шарику: повесить или открыть (всегда выигрыш на pick).
   *
   * @param {number} index
   */
  function handleBallTap(index) {
    if (phase === 'gift_opened' || phase === 'done' || phase === 'opening') return;
    if (opening || lockRef.current) return;
    if (phase === 'hang' && !eventOpen) return;

    if (phase === 'hang') {
      if (hungFlags[index]) return;
      const nextHung = hung + 1;
      const nextFlags = hungFlags.slice();
      nextFlags[index] = true;
      setHungFlags(nextFlags);
      setHung(nextHung);
      if (nextHung < ORNAMENTS_REQUIRED) {
        const left = ORNAMENTS_REQUIRED - nextHung;
        setHint(`Отлично! Осталось повесить: ${left} ${pluralBall(left)}`);
      } else {
        setPhase('pick');
        setHint('Красота! Теперь нажми на любой шарик — внутри подарок!');
      }
      return;
    }

    if (phase === 'pick') {
      if (previewOnly) {
        setHint('Режим проверки: подарок могут открыть только участники ивента');
        return;
      }
      void openBall(index);
    }
  }

  async function saveGiftImage() {
    if (!giftImageUrl) {
      showAlert('Картинка ещё не загружена', 'error');
      return;
    }
    try {
      const anchor = document.createElement('a');
      anchor.href = giftImageUrl;
      anchor.download = 'novogodniy-podarok.jpg';
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      showAlert('Картинка сохранена', 'success');
    } catch {
      showAlert('Не удалось сохранить картинку', 'error');
    }
  }

  function copyLink() {
    if (!gift?.link_url) return;
    navigator.clipboard?.writeText(gift.link_url).then(
      () => showAlert('Ссылка скопирована', 'success'),
      () => showAlert('Не удалось скопировать', 'error'),
    );
  }

  const canPlay = !accessDenied && (eventOpen || phase === 'gift_opened' || phase === 'pick' || phase === 'opening');

  return (
    <div className={styles.page}>
      <button type="button" className={styles.back} onClick={onBack} aria-label="Назад">
        ‹
      </button>
      <h2 className={styles.title}>Новогодняя ёлка</h2>

      {phase === 'gift_opened' && gift ? (
        <button type="button" className={styles.mine} onClick={() => setShowCert(true)}>
          🎁 Мой подарок
        </button>
      ) : null}

      <svg
        className={styles.bg}
        viewBox="0 0 400 820"
        preserveAspectRatio="xMidYMax slice"
        aria-hidden="true"
        dangerouslySetInnerHTML={{ __html: bgMarkup }}
      />

      <div
        className={`${styles.playArea}${phase === 'gift_opened' ? ` ${styles.playAreaWithGift}` : ''}`}
        ref={playAreaRef}
      >
      <div
        className={styles.stage}
        ref={stageRef}
        id="ny-stage"
        style={{ width: `${stageSize.width}px`, height: `${stageSize.height}px` }}
      >
        <svg
          className={styles.tree}
          viewBox="0 0 320 400"
          preserveAspectRatio="xMidYMid meet"
          aria-hidden="true"
          dangerouslySetInnerHTML={{ __html: treeMarkup }}
        />
        {Array.from({ length: ORNAMENTS_REQUIRED }, (_, index) => {
          const isHung = hungFlags[index];
          const hungOrder = hungFlags.reduce((acc, flag, i) => {
            if (flag) acc.push(i);
            return acc;
          }, []);
          const slotIndex = hungOrder.indexOf(index);
          const pos = isHung && slotIndex >= 0 ? SLOT_XY[slotIndex] : [TRAY_X[index], 368];
          const classNames = [
            styles.ball,
            !isHung && phase === 'hang' ? styles.tray : '',
            isHung && phase === 'pick' ? styles.ready : '',
            pickedIndex !== null &&
            pickedIndex !== index &&
            (phase === 'opening' || phase === 'gift_opened')
              ? styles.dim
              : '',
          ]
            .filter(Boolean)
            .join(' ');
          return (
            <button
              key={index}
              type="button"
              data-ball={index}
              className={classNames}
              style={{
                left: `${(pos[0] / STAGE_W) * 100}%`,
                top: `${(pos[1] / STAGE_H) * 100}%`,
                '--d': `${index * 0.25}s`,
              }}
              aria-label={`Шарик ${index + 1}`}
              disabled={!canPlay || phase === 'opening' || phase === 'done'}
              onClick={() => handleBallTap(index)}
              dangerouslySetInnerHTML={{ __html: buildOrnamentMarkup(index) }}
            />
          );
        })}
      </div>
      </div>

      <div className={styles.santa}>
        <span className={styles.santaFace} aria-hidden="true">
          🎅
        </span>
        <p>{hint}</p>
      </div>

      <canvas className={styles.snow} ref={canvasRef} />

      {showCert && gift ? (
        <div className={styles.cert}>
          <button type="button" className={styles.x} onClick={() => setShowCert(false)} aria-label="Закрыть">
            ×
          </button>
          <div className={styles.cc}>
            <small>{gift.title || 'Твой подарок — сертификат'}</small>
            <h3>{gift.nominal || 'Подарок'}</h3>
            {gift.original_filename ? <em>{gift.original_filename}</em> : null}
            {giftImageUrl ? <img className={styles.certImg} src={giftImageUrl} alt="Сертификат" /> : null}
            <button
              type="button"
              className={styles.cb}
              onClick={() => gift.link_url && openExternalLink(gift.link_url)}
            >
              Открыть сертификат
            </button>
            <button type="button" className={`${styles.cb} ${styles.cbSecondary}`} onClick={saveGiftImage}>
              Сохранить картинку
            </button>
            <button type="button" className={`${styles.cb} ${styles.cbSecondary}`} onClick={copyLink}>
              Скопировать ссылку
            </button>
          </div>
        </div>
      ) : null}

      {errorCard ? (
        <div className={styles.overlay}>
          <div className={styles.overlayCard}>
            <p>{errorCard.message}</p>
            <button type="button" onClick={() => errorCard.retry?.()}>
              Повторить
            </button>
          </div>
        </div>
      ) : null}

      {loading ? (
        <div className={styles.overlay}>
          <div className={styles.overlayCard}>
            <p>Загрузка…</p>
          </div>
        </div>
      ) : null}

      {!loading &&
      !eventOpen &&
      phase !== 'gift_opened' &&
      phase !== 'pick' &&
      phase !== 'opening' ? (
        <div className={styles.overlay}>
          <div className={styles.overlayCard}>
            <p>{eventEnded || noStock ? hint : 'Ивент пока недоступен'}</p>
            <button type="button" onClick={onBack}>
              На главную
            </button>
          </div>
        </div>
      ) : null}

      {!loading && noStock && phase === 'done' ? (
        <div className={styles.overlay}>
          <div className={styles.overlayCard}>
            <p>{hint}</p>
            <button type="button" onClick={onBack}>
              На главную
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
}

export default NewYearGiftPage;
