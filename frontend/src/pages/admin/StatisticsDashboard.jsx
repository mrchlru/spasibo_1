// frontend/src/pages/admin/StatisticsDashboard.jsx

import React, { useState } from 'react';
import styles from './StatisticsDashboard.module.css';
import { FaChartBar, FaHourglassHalf, FaStar, FaChartLine, FaUsersSlash, FaCoins, FaChartPie, FaFileExcel, FaClock, FaHeart, FaMobileAlt, FaPaperPlane, FaShoppingBag } from 'react-icons/fa';
import DateRangePicker from '../../components/DateRangePicker';
import { exportConsolidatedReport } from '../../api';
import { downloadExcelBlob } from '../../utils/downloadBlob';

// Импорты всех компонентов-отчётов
import GeneralStats from './stats/GeneralStats';
import HourlyActivityPage from './stats/HourlyActivityPage';
import UserEngagementPage from './stats/UserEngagementPage';
import PopularItemsPage from './stats/PopularItemsPage';
import PurchaseReportPage from './stats/PurchaseReportPage';
import FavoriteItemsPage from './stats/FavoriteItemsPage';
import InactiveUsersPage from './stats/InactiveUsersPage';
import EconomyBalancePage from './stats/EconomyBalancePage';
import LoginActivityPage from './stats/LoginActivityPage';
import ActiveUserRatioPage from './stats/ActiveUserRatioPage';
import AverageSessionDurationPage from './stats/AverageSessionDurationPage';
import ClientPlatformStatsPage from './stats/ClientPlatformStatsPage';
import ActiveSendersPage from './stats/ActiveSendersPage';
import { formatDateForApiFromDate } from '../../utils/dateFormatter';

const StatisticsDashboard = () => {
    const [activeTab, setActiveTab] = useState('general');
    const [startDate, setStartDate] = useState(null);
    const [endDate, setEndDate] = useState(null);
    const [isExporting, setIsExporting] = useState(false);

    const handleConsolidatedExport = async () => {
        setIsExporting(true);
        try {
            const formattedStartDate = formatDateForApiFromDate(startDate);
            const formattedEndDate = formatDateForApiFromDate(endDate);
            
            const response = await exportConsolidatedReport(formattedStartDate, formattedEndDate);
            await downloadExcelBlob(response, 'consolidated_report.xlsx');
        } catch (err) {
            console.error('Ошибка при экспорте сводного отчета:', err);
            alert(err.message || 'Не удалось скачать сводный отчет.');
        } finally {
            setIsExporting(false);
        }
    };

    const tabs = [
        { id: 'general', label: 'Дашборд', icon: <FaChartBar />, dateDependent: true },
        { id: 'duration', label: 'Время сессии', icon: <FaClock />, dateDependent: true },
        { id: 'hourly', label: 'Спасибо', icon: <FaHourglassHalf />, dateDependent: true },
        // { id: 'logins', label: 'Заходы', icon: <FaSignInAlt />, dateDependent: true },
        { id: 'platforms', label: 'Платформы', icon: <FaMobileAlt />, dateDependent: false },
        { id: 'active_senders', label: 'Отправители', icon: <FaPaperPlane />, dateDependent: false },
        { id: 'ratio', label: 'Акт/Неакт', icon: <FaChartPie />, dateDependent: false },
        { id: 'engagement', label: 'Лидеры', icon: <FaStar />, dateDependent: false },
        { id: 'popular', label: 'Товары', icon: <FaChartLine />, dateDependent: false },
        { id: 'purchases', label: 'Покупки', icon: <FaShoppingBag />, dateDependent: false },
        { id: 'favorites', label: 'Избранное', icon: <FaHeart />, dateDependent: false },
        { id: 'inactive', label: 'Неактивные', icon: <FaUsersSlash />, dateDependent: false },
        { id: 'economy', label: 'Экономика', icon: <FaCoins />, dateDependent: false },
    ];

    const renderActiveComponent = () => {
        const dateProps = {
            startDate: formatDateForApiFromDate(startDate),
            endDate: formatDateForApiFromDate(endDate)
        };
        switch (activeTab) {
            case 'general': return <GeneralStats {...dateProps} />;
            case 'duration': return <AverageSessionDurationPage {...dateProps} />; // <-- Новый
            case 'hourly': return <HourlyActivityPage {...dateProps} />;
            // case 'logins': return <LoginActivityPage {...dateProps} />;
            case 'platforms': return <ClientPlatformStatsPage />;
            case 'active_senders': return <ActiveSendersPage />;
            case 'ratio': return <ActiveUserRatioPage />;
            case 'engagement': return <UserEngagementPage />;
            case 'popular': return <PopularItemsPage />;
            case 'purchases': return <PurchaseReportPage />;
            case 'favorites': return <FavoriteItemsPage />;
            case 'inactive': return <InactiveUsersPage />;
            case 'economy': return <EconomyBalancePage />;
            default: return <GeneralStats {...dateProps} />;
        }
    };

    const isDateFilterVisible = tabs.find(tab => tab.id === activeTab)?.dateDependent;

    return (
        <div className={styles.statsContainer}>
            <div className={styles.tabsContainer}>
                {tabs.map(tab => (
                    <button
                        key={tab.id}
                        className={`${styles.tab} ${activeTab === tab.id ? styles.tabActive : styles.tabCollapsed}`}
                        onClick={() => setActiveTab(tab.id)}
                    >
                        <span className={styles.tabIcon}>{tab.icon}</span>
                        <span className={styles.tabLabel}>{tab.label}</span>
                    </button>
                ))}
            </div>

            <div className={styles.controlsContainer}>
                {isDateFilterVisible && (
                    <DateRangePicker 
                        startDate={startDate}
                        setStartDate={setStartDate}
                        endDate={endDate}
                        setEndDate={setEndDate}
                    />
                )}
                <button
                    className={styles.consolidatedExportButton}
                    onClick={handleConsolidatedExport}
                    disabled={isExporting}
                >
                    <FaFileExcel />
                    {isExporting ? 'Формируем отчет...' : 'Скачать сводный отчет'}
                </button>
            </div> {/* <-- ВОТ ЭТОТ ЗАКРЫВАЮЩИЙ ТЕГ БЫЛ ПРОПУЩЕН */}

            <div className={styles.content}>
                {renderActiveComponent()}
            </div>
        </div>
    );
};

export default StatisticsDashboard;
