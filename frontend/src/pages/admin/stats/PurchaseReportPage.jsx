import React, { useEffect, useState } from 'react';
import { FaFileExcel } from 'react-icons/fa';
import { exportPurchaseReport, getPurchaseReport } from '../../../api';
import { downloadExcelBlob } from '../../../utils/downloadBlob';
import { useModalAlert } from '../../../contexts/ModalAlertContext';
import styles from './PurchaseReportPage.module.css';

/**
 * Сводка покупок магазина за всё время и выгрузка Excel.
 */
function PurchaseReportPage() {
  const { showAlert } = useModalAlert();
  const [report, setReport] = useState(null);
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState(false);

  useEffect(() => {
    let cancelled = false;
    async function loadReport() {
      try {
        setLoading(true);
        const response = await getPurchaseReport();
        if (!cancelled) {
          setReport(response.data);
        }
      } catch {
        if (!cancelled) {
          showAlert('Не удалось загрузить отчёт по покупкам', 'error');
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }
    void loadReport();
    return () => {
      cancelled = true;
    };
  }, [showAlert]);

  async function handleExport() {
    setExporting(true);
    try {
      const response = await exportPurchaseReport();
      await downloadExcelBlob(response, 'purchases_report.xlsx');
    } catch (error) {
      showAlert(error.message || 'Не удалось выгрузить отчёт', 'error');
    } finally {
      setExporting(false);
    }
  }

  if (loading) {
    return <p>Загрузка отчёта по покупкам...</p>;
  }

  if (!report) {
    return <p>Нет данных по покупкам.</p>;
  }

  const totals = report.totals || {};

  return (
    <div className={styles.wrap}>
      <div className={styles.header}>
        <h2>Покупки за всё время</h2>
        <button
          type="button"
          className={styles.exportBtn}
          onClick={() => void handleExport()}
          disabled={exporting}
        >
          <FaFileExcel />
          {exporting ? 'Формируем файл…' : 'Скачать Excel'}
        </button>
      </div>
      <p className={styles.note}>{report.price_note}</p>
      <div className={styles.cards}>
        <div className={styles.card}>
          <span>Учтено покупок</span>
          <b>{formatNumber(totals.purchases_counted)}</b>
        </div>
        <div className={styles.card}>
          <span>Спасибок</span>
          <b>{formatNumber(totals.spasibo_total)}</b>
        </div>
        <div className={styles.card}>
          <span>Покупателей</span>
          <b>{formatNumber(totals.buyers_count)}</b>
        </div>
        <div className={styles.card}>
          <span>Товаров</span>
          <b>{formatNumber(totals.items_count)}</b>
        </div>
      </div>

      <h3>Сводка по товарам</h3>
      <ReportTable
        columns={['Товар', 'Покупок', 'Спасибок', 'Покупателей']}
        rows={(report.items || []).map((item) => [
          item.item_name,
          formatNumber(item.purchase_count),
          formatNumber(item.spasibo_total),
          formatNumber(item.buyers_count),
        ])}
      />

      <h3>По месяцам</h3>
      <ReportTable
        columns={['Месяц', 'Покупок', 'Спасибок', 'Покупателей', 'Товаров']}
        rows={(report.months || []).map((item) => [
          item.month,
          formatNumber(item.purchase_count),
          formatNumber(item.spasibo_total),
          formatNumber(item.buyers_count),
          formatNumber(item.items_count),
        ])}
      />
    </div>
  );
}

/**
 * Простая таблица отчёта.
 */
function ReportTable({ columns, rows }) {
  if (!rows.length) {
    return <p className={styles.note}>Покупок пока нет.</p>;
  }
  return (
    <div className={styles.tableWrap}>
      <table className={styles.table}>
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column}>{column}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={`${row[0]}-${index}`}>
              {row.map((cell, cellIndex) => (
                <td key={`${columns[cellIndex]}-${cellIndex}`}>{cell}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/**
 * Форматирует число с пробелами тысяч.
 */
function formatNumber(value) {
  return Number(value || 0).toLocaleString('ru-RU');
}

export default PurchaseReportPage;
