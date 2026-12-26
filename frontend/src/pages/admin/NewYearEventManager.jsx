import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import styles from '../AdminPage.module.css';
import localStyles from './NewYearEventManager.module.css';
import {
  addAdminNyEligible,
  deleteAdminNyCertificate,
  exportAdminNyStatsCsv,
  fetchAuthedMediaUrl,
  forceEndAdminNyEvent,
  getAdminNyCertificates,
  getAdminNyEligible,
  getAdminNyPhotos,
  getAdminNySettings,
  getAdminNyStats,
  patchAdminNyCertificate,
  patchAdminNySettings,
  removeAdminNyEligible,
  resetAdminNyParticipant,
  uploadAdminNyCertificates,
} from '../../api';
import { useModalAlert } from '../../contexts/ModalAlertContext';
import { useInfiniteScroll } from '../../hooks/useInfiniteScroll';
import { downloadExcelBlob } from '../../utils/downloadBlob';

const TABS = [
  { id: 'certificates', label: 'Сертификаты' },
  { id: 'stats', label: 'Статистика' },
  { id: 'photos', label: 'Участники' },
  { id: 'access', label: 'Доступ' },
  { id: 'settings', label: 'Настройки' },
];

const CERT_PAGE_SIZE = 40;

/**
 * Админ-раздел новогоднего ивента.
 */
function NewYearEventManager() {
  const { showAlert } = useModalAlert();
  const [tab, setTab] = useState('certificates');
  const [settings, setSettings] = useState(null);
  const [savingSettings, setSavingSettings] = useState(false);
  const [forceEnding, setForceEnding] = useState(false);
  const [certs, setCerts] = useState([]);
  const [certFilter, setCertFilter] = useState('');
  const [certQuery, setCertQuery] = useState('');
  const [certPage, setCertPage] = useState(1);
  const [certTotal, setCertTotal] = useState(0);
  const [certsHasMore, setCertsHasMore] = useState(false);
  const [certsLoading, setCertsLoading] = useState(false);
  const [certsLoadingMore, setCertsLoadingMore] = useState(false);
  const certsRequestId = useRef(0);
  const [stats, setStats] = useState(null);
  const [photos, setPhotos] = useState([]);
  const [thumbMap, setThumbMap] = useState({});
  const [uploadFiles, setUploadFiles] = useState([]);
  const [linksCsv, setLinksCsv] = useState(null);
  const [manualLinks, setManualLinks] = useState({});
  const [uploading, setUploading] = useState(false);
  const [uploadReport, setUploadReport] = useState(null);
  const [eligible, setEligible] = useState([]);
  const [eligibleQuery, setEligibleQuery] = useState('');
  const [eligibleUserId, setEligibleUserId] = useState('');
  const [eligibleBusy, setEligibleBusy] = useState(false);

  async function refreshSettings() {
    const response = await getAdminNySettings();
    setSettings(response.data);
  }

  /**
   * Загружает первую страницу сертификатов текущей вкладки.
   */
  async function refreshCerts() {
    const requestId = certsRequestId.current + 1;
    certsRequestId.current = requestId;
    setCertsLoading(true);
    try {
      const response = await getAdminNyCertificates({
        status: certFilter || undefined,
        q: certQuery || undefined,
        page: 1,
        page_size: CERT_PAGE_SIZE,
      });
      if (requestId !== certsRequestId.current) {
        return;
      }
      const items = response.data.items || [];
      const total = Number(response.data.total || 0);
      const pageSize = Number(response.data.page_size || CERT_PAGE_SIZE);
      setCerts(items);
      setCertPage(1);
      setCertTotal(total);
      setCertsHasMore(items.length < total);
    } finally {
      if (requestId === certsRequestId.current) {
        setCertsLoading(false);
      }
    }
  }

  /**
   * Догружает следующую страницу сертификатов при скролле.
   */
  const loadMoreCerts = useCallback(async () => {
    if (certsLoading || certsLoadingMore || !certsHasMore) {
      return;
    }
    const requestId = certsRequestId.current;
    const nextPage = certPage + 1;
    setCertsLoadingMore(true);
    try {
      const response = await getAdminNyCertificates({
        status: certFilter || undefined,
        q: certQuery || undefined,
        page: nextPage,
        page_size: CERT_PAGE_SIZE,
      });
      if (requestId !== certsRequestId.current) {
        return;
      }
      const items = response.data.items || [];
      const total = Number(response.data.total || 0);
      const pageSize = Number(response.data.page_size || CERT_PAGE_SIZE);
      setCerts((prev) => {
        const seen = new Set(prev.map((item) => item.id));
        return [...prev, ...items.filter((item) => !seen.has(item.id))];
      });
      setCertPage(nextPage);
      setCertTotal(total);
      setCertsHasMore(nextPage * pageSize < total && items.length > 0);
    } catch {
      showAlert('Не удалось догрузить сертификаты', 'error');
    } finally {
      if (requestId === certsRequestId.current) {
        setCertsLoadingMore(false);
      }
    }
  }, [certFilter, certPage, certQuery, certsHasMore, certsLoading, certsLoadingMore, showAlert]);

  const loadMoreCertsRef = useInfiniteScroll({
    hasMore: tab === 'certificates' && certsHasMore,
    isLoading: certsLoading || certsLoadingMore,
    onLoadMore: loadMoreCerts,
  });

  async function refreshStats() {
    const response = await getAdminNyStats();
    setStats(response.data);
  }

  async function refreshEligible() {
    const response = await getAdminNyEligible();
    setEligible(response.data.items || []);
  }

  async function refreshPhotos() {
    const response = await getAdminNyPhotos();
    setPhotos(response.data.items || []);
    const next = {};
    await Promise.all(
      (response.data.items || [])
        .filter((item) => item.thumb_url)
        .map(async (item) => {
          try {
            next[item.user_id] = await fetchAuthedMediaUrl(item.thumb_url);
          } catch {
            /* ignore */
          }
        }),
    );
    setThumbMap((prev) => ({ ...prev, ...next }));
  }

  useEffect(() => {
    if (tab !== 'settings') {
      return undefined;
    }
    void refreshSettings().catch(() => showAlert('Не удалось загрузить настройки', 'error'));
    return undefined;
  }, [tab, showAlert]);

  useEffect(() => {
    if (tab === 'certificates') {
      void refreshCerts().catch(() => showAlert('Не удалось загрузить сертификаты', 'error'));
    }
    if (tab === 'stats') {
      void refreshStats().catch(() => showAlert('Не удалось загрузить статистику', 'error'));
    }
    if (tab === 'photos') {
      void refreshPhotos().catch(() => showAlert('Не удалось загрузить фото', 'error'));
    }
    if (tab === 'access') {
      void refreshEligible().catch(() => showAlert('Не удалось загрузить список доступа', 'error'));
    }
    // Список и превью грузятся только после входа в раздел ивента и на нужной вкладке.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, certFilter]);

  const previewRows = useMemo(
    () =>
      uploadFiles.map((file) => ({
        file,
        link: manualLinks[file.name] || '',
      })),
    [uploadFiles, manualLinks],
  );

  async function handleUpload() {
    if (!uploadFiles.length) {
      showAlert('Выберите файлы сертификатов (JPG/PNG/WEBP/PDF или ZIP)', 'error');
      return;
    }
    setUploading(true);
    setUploadReport(null);
    try {
      const linksJson = {};
      previewRows.forEach((row) => {
        if (row.link) linksJson[row.file.name] = { link: row.link };
      });
      const response = await uploadAdminNyCertificates({
        files: uploadFiles,
        linksJson,
        linksCsv,
        comment: 'admin-upload',
      });
      setUploadReport(response.data);
      const created = Number(response.data?.created || 0);
      showAlert(
        response.data.message || (created > 0 ? 'Загрузка завершена' : 'Файлы не загружены'),
        created > 0 ? 'success' : 'error',
      );
      if (created > 0) {
        setUploadFiles([]);
        setLinksCsv(null);
        setManualLinks({});
        await refreshCerts();
        await refreshStats();
      }
    } catch (error) {
      const detail = error.response?.data?.detail;
      let message = 'Ошибка загрузки';
      if (typeof detail === 'string') {
        message = detail;
      } else if (Array.isArray(detail)) {
        message = detail
          .map((item) => item?.msg || item?.detail || JSON.stringify(item))
          .join('; ');
      } else if (error.message) {
        message = error.message;
      }
      showAlert(message, 'error');
    } finally {
      setUploading(false);
    }
  }

  async function saveSettings(event) {
    event.preventDefault();
    if (!settings) return;
    if (settings.starts_at && settings.ends_at) {
      const startMs = new Date(settings.starts_at).getTime();
      const endMs = new Date(settings.ends_at).getTime();
      if (!Number.isNaN(startMs) && !Number.isNaN(endMs) && endMs <= startMs) {
        showAlert('Дата окончания должна быть позже даты начала', 'error');
        return;
      }
    }
    setSavingSettings(true);
    try {
      const response = await patchAdminNySettings({
        is_active: Boolean(settings.is_active),
        starts_at: settings.starts_at || null,
        ends_at: settings.ends_at || null,
        low_stock_threshold: Number(settings.low_stock_threshold) || 0,
      });
      setSettings(response.data);
      showAlert('Настройки сохранены', 'success');
    } catch (error) {
      const detail = error.response?.data?.detail;
      showAlert(typeof detail === 'string' ? detail : 'Не удалось сохранить', 'error');
    } finally {
      setSavingSettings(false);
    }
  }

  async function handleForceEnd() {
    if (
      !window.confirm(
        'Жёстко завершить ивент? Плашка на главной и кнопка в профиле пропадут сразу (без 14 дней).',
      )
    ) {
      return;
    }
    setForceEnding(true);
    try {
      const response = await forceEndAdminNyEvent();
      setSettings(response.data);
      showAlert('Ивент жёстко завершён', 'success');
    } catch (error) {
      const detail = error.response?.data?.detail;
      showAlert(typeof detail === 'string' ? detail : 'Не удалось завершить', 'error');
    } finally {
      setForceEnding(false);
    }
  }

  function toLocalInput(value) {
    if (!value) return '';
    // API отдаёт UTC с Z — показываем в локальном времени админа.
    const raw = typeof value === 'string' && !/[zZ]|[+-]\d{2}:\d{2}$/.test(value) ? `${value}Z` : value;
    const date = new Date(raw);
    if (Number.isNaN(date.getTime())) return '';
    const pad = (n) => String(n).padStart(2, '0');
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }

  return (
    <div className={localStyles.wrap}>
      <h2 className={styles.sectionTitle || localStyles.title}>Новогодний ивент</h2>
      <div className={localStyles.tabs}>
        {TABS.map((item) => (
          <button
            key={item.id}
            type="button"
            className={`${localStyles.tab}${tab === item.id ? ` ${localStyles.tabActive}` : ''}`}
            onClick={() => setTab(item.id)}
          >
            {item.label}
          </button>
        ))}
      </div>

      {tab === 'settings' && !settings ? (
        <p className={localStyles.hint}>Загрузка настроек…</p>
      ) : null}

      {tab === 'settings' && settings ? (
        <form className={localStyles.form} onSubmit={saveSettings}>
          <label className={localStyles.check}>
            <input
              type="checkbox"
              checked={Boolean(settings.is_active)}
              onChange={(e) => setSettings({ ...settings, is_active: e.target.checked })}
            />
            Ивент включён
          </label>
          <label>
            Начало
            <input
              type="datetime-local"
              value={toLocalInput(settings.starts_at)}
              onChange={(e) =>
                setSettings({
                  ...settings,
                  starts_at: e.target.value ? new Date(e.target.value).toISOString() : null,
                })
              }
            />
          </label>
          <label>
            Конец
            <input
              type="datetime-local"
              value={toLocalInput(settings.ends_at)}
              onChange={(e) =>
                setSettings({
                  ...settings,
                  ends_at: e.target.value ? new Date(e.target.value).toISOString() : null,
                })
              }
            />
          </label>
          <label>
            Порог низкого остатка
            <input
              type="number"
              min={0}
              value={settings.low_stock_threshold || 0}
              onChange={(e) =>
                setSettings({ ...settings, low_stock_threshold: Number(e.target.value) })
              }
            />
          </label>
          <p className={localStyles.hint}>
            Механика: украсить ёлку (4 шарика) → тап по шарику выдаёт сертификат (всегда
            выигрыш). Claim только при открытии. Сброс открытого подарка отключает
            сертификат (в банк не возвращает). Плашка на главной после окончания ещё 14
            дней, затем только профиль. Жёсткое завершение сразу убирает плашку и кнопку
            в профиле. Даты в UTC. Окно сейчас:{' '}
            {settings.window_open ? 'открыто' : 'закрыто'}
            {settings.force_ended ? ' · жёстко завершён' : ''}
          </p>
          <button type="submit" className={styles.gridButton} disabled={savingSettings}>
            {savingSettings ? 'Сохранение…' : 'Сохранить'}
          </button>
          <button
            type="button"
            className={styles.gridButton}
            disabled={forceEnding || Boolean(settings.force_ended)}
            onClick={() => void handleForceEnd()}
          >
            {settings.force_ended
              ? 'Уже жёстко завершён'
              : forceEnding
                ? 'Завершение…'
                : 'Жёстко завершить'}
          </button>
        </form>
      ) : null}

      {tab === 'certificates' ? (
        <div className={localStyles.block}>
          <h3>Загрузка пакета</h3>
          <p className={localStyles.hint}>
            1) Выберите файлы сертификатов: JPG, PNG, WEBP, GIF, PDF или ZIP.
            Одинаковые бланки можно загружать копиями — каждый файл станет отдельным сертификатом.
            Файл уходит в S3 в папку по имени; если ссылку не указать — в системе появится ссылка на сам файл.
          </p>
          <input
            type="file"
            accept="image/*,.pdf,application/pdf,.zip"
            multiple
            onChange={(e) => setUploadFiles(Array.from(e.target.files || []))}
          />
          <p className={localStyles.hint}>
            2) По желанию: CSV/XLSX со ссылками (колонки file_name, link) или https-ссылка вручную.
            Текст без http:// будет сохранён как название, а не как ссылка.
          </p>
          <input
            type="file"
            accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            onChange={(e) => setLinksCsv(e.target.files?.[0] || null)}
          />
          <div className={localStyles.previewList}>
            {previewRows.map((row) => (
              <div key={row.file.name} className={localStyles.previewRow}>
                <span>{row.file.name}</span>
                <input
                  placeholder="https://… (необязательно)"
                  value={row.link}
                  onChange={(e) =>
                    setManualLinks((prev) => ({ ...prev, [row.file.name]: e.target.value }))
                  }
                />
              </div>
            ))}
          </div>
          <button type="button" className={styles.gridButton} disabled={uploading} onClick={handleUpload}>
            {uploading ? 'Загрузка…' : `Загрузить файлы (${uploadFiles.length || 0})`}
          </button>
          {uploadReport ? (
            <div className={localStyles.report}>
              <p>{uploadReport.message}</p>
              {(uploadReport.errors || []).slice(0, 20).map((err) => (
                <div key={`${err.file_name}-${err.error}`}>
                  {err.file_name}: {err.error}
                </div>
              ))}
            </div>
          ) : null}

          <h3>Список</h3>
          <div className={localStyles.filters}>
            <select value={certFilter} onChange={(e) => setCertFilter(e.target.value)}>
              <option value="">Все статусы</option>
              <option value="available">Доступен</option>
              <option value="issued">Выдан</option>
              <option value="disabled">Отключён</option>
            </select>
            <input
              placeholder="Поиск"
              value={certQuery}
              onChange={(e) => setCertQuery(e.target.value)}
            />
            <button
              type="button"
              onClick={() => {
                void refreshCerts().catch(() => showAlert('Не удалось загрузить сертификаты', 'error'));
              }}
            >
              Найти
            </button>
          </div>
          <p className={localStyles.hint}>
            {certsLoading
              ? 'Загрузка сертификатов…'
              : `Показано ${certs.length} из ${certTotal}`}
          </p>
          <div className={localStyles.certGrid}>
            {certs.map((cert) => (
              <div key={cert.id} className={localStyles.certCard}>
                <CertThumb thumbUrl={cert.thumb_url} placeholderClass={localStyles.ph} />
                <div>
                  <b>#{cert.id}</b> · {cert.status}
                  <div>{cert.title || cert.original_filename || cert.nominal || '—'}</div>
                  <div className={localStyles.small}>{cert.link_url || '—'}</div>
                  {cert.file_url && cert.file_url !== cert.link_url ? (
                    <div className={localStyles.small}>{cert.file_url}</div>
                  ) : null}
                  {cert.issued_to_name ? (
                    <div className={localStyles.small}>
                      → {cert.issued_to_name}
                    </div>
                  ) : null}
                </div>
                <div className={localStyles.certActions}>
                  {cert.status !== 'issued' ? (
                    <>
                      <button
                        type="button"
                        onClick={async () => {
                          const link = window.prompt('Новая ссылка', cert.link_url);
                          if (!link) return;
                          await patchAdminNyCertificate(cert.id, { link_url: link });
                          await refreshCerts();
                        }}
                      >
                        Ссылка
                      </button>
                      <button
                        type="button"
                        onClick={async () => {
                          await patchAdminNyCertificate(cert.id, {
                            status: cert.status === 'disabled' ? 'available' : 'disabled',
                          });
                          await refreshCerts();
                        }}
                      >
                        {cert.status === 'disabled' ? 'Включить' : 'Отключить'}
                      </button>
                      <button
                        type="button"
                        onClick={async () => {
                          await deleteAdminNyCertificate(cert.id);
                          await refreshCerts();
                        }}
                      >
                        Удалить
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      onClick={async () => {
                        if (!window.confirm('Аннулировать выданный сертификат?')) return;
                        await patchAdminNyCertificate(cert.id, { action: 'revoke' });
                        await refreshCerts();
                      }}
                    >
                      Аннулировать
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
          {certsHasMore ? (
            <div ref={loadMoreCertsRef} className={localStyles.loadMoreSentinel} aria-hidden="true" />
          ) : null}
          {certsLoadingMore ? <p className={localStyles.hint}>Догружаем сертификаты…</p> : null}
        </div>
      ) : null}

      {tab === 'stats' && stats ? (
        <div className={localStyles.block}>
          <div className={localStyles.statCards}>
            <div className={localStyles.statCard}>
              Всего: {stats.totals.certificates}
            </div>
            <div className={localStyles.statCard}>
              Выдано: {stats.totals.issued} ({stats.totals.issued_percent}%)
            </div>
            <div className={localStyles.statCard}>
              Осталось: {stats.totals.available}
              {stats.totals.low_stock ? ' ⚠ низкий остаток' : ''}
            </div>
            <div className={localStyles.statCard}>NO_STOCK: {stats.no_stock_count}</div>
          </div>
          <p>
            Воронка: открыли экран {stats.funnel.open_screen} → участники{' '}
            {stats.funnel.participants ?? stats.funnel.photo_uploaded} → подарок{' '}
            {stats.funnel.gift_opened}
          </p>
          <button
            type="button"
            className={styles.gridButton}
            onClick={async () => {
              const response = await exportAdminNyStatsCsv();
              await downloadExcelBlob(response, 'ny-event-issued.csv');
            }}
          >
            Экспорт CSV
          </button>
          <div className={localStyles.tableWrap}>
            <table className={localStyles.table}>
              <thead>
                <tr>
                  <th>Сотрудник</th>
                  <th>Подразделение</th>
                  <th>Номинал</th>
                  <th>Дата</th>
                </tr>
              </thead>
              <tbody>
                {(stats.recipients || []).map((row) => (
                  <tr key={`${row.certificate_id}-${row.user_id}`}>
                    <td>{row.name}</td>
                    <td>{row.department}</td>
                    <td>{row.nominal || '—'}</td>
                    <td>{row.issued_at ? new Date(row.issued_at).toLocaleString('ru-RU') : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {tab === 'access' ? (
        <div className={localStyles.block}>
          <p className={localStyles.hint}>
            Ивент, плашка и новогодняя новость доступны только сотрудникам из этого списка.
            Админы могут открыть ёлку для проверки, но подарок без записи в списке не выдаётся.
          </p>
          <form
            className={localStyles.filters}
            onSubmit={async (event) => {
              event.preventDefault();
              const userId = Number.parseInt(eligibleUserId, 10);
              if (!Number.isFinite(userId) || userId <= 0) {
                showAlert('Укажите ID сотрудника', 'error');
                return;
              }
              setEligibleBusy(true);
              try {
                await addAdminNyEligible(userId);
                setEligibleUserId('');
                await refreshEligible();
                showAlert('Сотрудник добавлен в список', 'success');
              } catch (error) {
                const detail = error.response?.data?.detail;
                showAlert(typeof detail === 'string' ? detail : 'Не удалось добавить', 'error');
              } finally {
                setEligibleBusy(false);
              }
            }}
          >
            <input
              placeholder="ID сотрудника"
              value={eligibleUserId}
              onChange={(e) => setEligibleUserId(e.target.value)}
            />
            <button type="submit" disabled={eligibleBusy}>
              Добавить
            </button>
          </form>
          <div className={localStyles.filters}>
            <input
              placeholder="Поиск по имени, отделу или ID"
              value={eligibleQuery}
              onChange={(e) => setEligibleQuery(e.target.value)}
            />
          </div>
          <p className={localStyles.hint}>В списке: {eligible.length}</p>
          <div className={localStyles.tableWrap}>
            <table className={localStyles.table}>
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Сотрудник</th>
                  <th>Подразделение</th>
                  <th>Статус</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {eligible
                  .filter((row) => {
                    const q = eligibleQuery.trim().toLowerCase();
                    if (!q) return true;
                    return [row.user_id, row.name, row.department, row.status]
                      .join(' ')
                      .toLowerCase()
                      .includes(q);
                  })
                  .map((row) => (
                    <tr key={row.user_id}>
                      <td>{row.user_id}</td>
                      <td>{row.name}</td>
                      <td>{row.department || '—'}</td>
                      <td>{row.status || '—'}</td>
                      <td>
                        <button
                          type="button"
                          disabled={eligibleBusy}
                          onClick={async () => {
                            if (!window.confirm(`Убрать ${row.name} из списка участников?`)) return;
                            setEligibleBusy(true);
                            try {
                              await removeAdminNyEligible(row.user_id);
                              await refreshEligible();
                            } catch (error) {
                              const detail = error.response?.data?.detail;
                              showAlert(typeof detail === 'string' ? detail : 'Не удалось убрать', 'error');
                            } finally {
                              setEligibleBusy(false);
                            }
                          }}
                        >
                          Убрать
                        </button>
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}

      {tab === 'photos' ? (
        <div className={localStyles.photoGrid}>
          {photos.length === 0 ? (
            <p className={localStyles.hint}>Пока нет участников</p>
          ) : null}
          {photos.map((photo) => (
            <div key={photo.user_id} className={localStyles.photoCard}>
              {thumbMap[photo.user_id] ? (
                <img src={thumbMap[photo.user_id]} alt="" />
              ) : (
                <div className={localStyles.ph} />
              )}
              <div>
                <b>{photo.name}</b>
                <div className={localStyles.small}>
                  {photo.gift_opened
                    ? 'подарок открыт'
                    : photo.gift_reserved
                      ? 'подарок зарезервирован'
                      : 'участвует'}
                </div>
                {photo.certificate_id ? (
                  <div className={localStyles.small}>сертификат #{photo.certificate_id}</div>
                ) : null}
              </div>
              <div className={localStyles.certActions}>
                <button
                  type="button"
                  className={localStyles.dangerBtn}
                  onClick={async () => {
                    const ok = window.confirm(
                      `Сбросить участие «${photo.name}»?\nСертификат вернётся в банк, пользователь сможет пройти ивент заново.`,
                    );
                    if (!ok) return;
                    try {
                      await resetAdminNyParticipant(photo.user_id);
                      await refreshPhotos();
                      showAlert('Участие сброшено', 'success');
                    } catch (error) {
                      const detail = error?.response?.data?.detail;
                      showAlert(
                        typeof detail === 'string' ? detail : 'Не удалось сбросить участие',
                        'error',
                      );
                    }
                  }}
                >
                  Сбросить участие
                </button>
              </div>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

/**
 * Превью сертификата: качает картинку только когда карточка почти на экране.
 */
function CertThumb({ thumbUrl, placeholderClass }) {
  const nodeRef = useRef(null);
  const [src, setSrc] = useState(null);

  useEffect(() => {
    setSrc(null);
    const node = nodeRef.current;
    if (!node || !thumbUrl) {
      return undefined;
    }
    let cancelled = false;
    let objectUrl = null;
    const loadThumb = () => {
      void fetchAuthedMediaUrl(thumbUrl)
        .then((url) => {
          if (cancelled) {
            URL.revokeObjectURL(url);
            return;
          }
          objectUrl = url;
          setSrc(url);
        })
        .catch(() => {});
    };
    if (typeof IntersectionObserver === 'undefined') {
      loadThumb();
      return () => {
        cancelled = true;
        if (objectUrl) {
          URL.revokeObjectURL(objectUrl);
        }
      };
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((entry) => entry.isIntersecting)) {
          return;
        }
        observer.disconnect();
        loadThumb();
      },
      { rootMargin: '240px' },
    );
    observer.observe(node);
    return () => {
      cancelled = true;
      observer.disconnect();
      if (objectUrl) {
        URL.revokeObjectURL(objectUrl);
      }
    };
  }, [thumbUrl]);

  return (
    <div ref={nodeRef} className={localStyles.thumbWrap}>
      {src ? <img src={src} alt="" /> : <div className={placeholderClass} />}
    </div>
  );
}

export default NewYearEventManager;
