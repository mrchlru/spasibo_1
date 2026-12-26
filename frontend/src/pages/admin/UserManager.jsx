// frontend/src/pages/admin/UserManager.jsx

import React, { useState, useEffect, useMemo } from 'react';
// --- ИЗМЕНЕНИЕ: Добавляем иконку FaDownload и функцию exportAllUsers ---
import { FaPencilAlt, FaTimes, FaDownload, FaKey, FaTrash } from 'react-icons/fa';
import {
  adminGetAllUsers,
  adminUpdateUser,
  adminDeleteUser,
  exportAllUsers,
  adminChangeUserPassword,
  adminDeleteUserPassword,
  adminGetUserTeamsBonusCard,
} from '../../api';
import { downloadExcelBlob } from '../../utils/downloadBlob';
import styles from '../AdminPage.module.css';
import userManagerStyles from './UserManager.module.css';
import { useModalAlert } from '../../contexts/ModalAlertContext';
import { useConfirmation } from '../../contexts/ConfirmationContext';
import { formatDateForDisplay } from '../../utils/dateFormatter';

/**
 * Поля PUT /admin/users/{id}.
 * Пароль сюда не входит: только через кнопку «Изменить пароль»,
 * иначе менеджер паролей браузера подставляет чужие значения при «Сохранить».
 */
const ADMIN_USER_UPDATE_FIELDS = [
    'first_name',
    'last_name',
    'department',
    'position',
    'phone_number',
    'date_of_birth',
    'balance',
    'tickets',
    'ticket_parts',
    'status',
    'is_admin',
    'login',
    'email',
    'browser_auth_enabled',
    'can_publish_feed_posts',
    'teams_bonus_card',
];

function buildEditUserFormState(user) {
    return {
        first_name: user.first_name || '',
        last_name: user.last_name || '',
        department: user.department || '',
        position: user.position || '',
        phone_number: user.phone_number || '',
        email: user.email || '',
        date_of_birth: formatDateForDisplay(user.date_of_birth),
        balance: user.balance ?? 0,
        tickets: user.tickets ?? 0,
        ticket_parts: user.ticket_parts ?? 0,
        status: user.status || 'approved',
        is_admin: Boolean(user.is_admin),
        login: user.login || '',
        browser_auth_enabled: user.browser_auth_enabled || false,
        can_publish_feed_posts: user.can_publish_feed_posts || false,
        teams_bonus_card: '',
    };
}

/**
 * Сравнивает значения формы для детекта реальных правок админа.
 */
function formValuesEqual(left, right) {
    if (typeof left === 'boolean' || typeof right === 'boolean') {
        return Boolean(left) === Boolean(right);
    }
    if (typeof left === 'number' || typeof right === 'number') {
        return Number(left) === Number(right);
    }
    return String(left ?? '') === String(right ?? '');
}

/**
 * В PUT уходят только поля, которые реально изменились относительно baseline.
 */
function pickChangedAdminUserPayload(formData, baseline, canGrantAdmin) {
    const payload = {};
    for (const key of ADMIN_USER_UPDATE_FIELDS) {
        if (!Object.prototype.hasOwnProperty.call(formData, key)) {
            continue;
        }
        if (key === 'is_admin' && !canGrantAdmin) {
            continue;
        }
        if (!formValuesEqual(formData[key], baseline?.[key])) {
            payload[key] = formData[key];
        }
    }
    return payload;
}

// Модальное окно для редактирования
function EditUserModal({ user, canGrantAdmin, onClose, onSave, onDelete, onChangePassword, onDeletePassword }) {
    const { confirm } = useConfirmation();
    const { showAlert } = useModalAlert();
    const [formData, setFormData] = useState(() => buildEditUserFormState(user));
    const [baselineForm, setBaselineForm] = useState(() => buildEditUserFormState(user));
    const [newPassword, setNewPassword] = useState('');
    const [showPasswordChange, setShowPasswordChange] = useState(false);
    const [teamsBonusEnabled, setTeamsBonusEnabled] = useState(false);
    const [teamsCardLoading, setTeamsCardLoading] = useState(false);

    useEffect(() => {
        const next = buildEditUserFormState(user);
        setFormData(next);
        setBaselineForm(next);
        setNewPassword('');
        setShowPasswordChange(false);
    }, [user.id]);

    useEffect(() => {
        let cancelled = false;
        setTeamsCardLoading(true);
        void adminGetUserTeamsBonusCard(user.id)
            .then((response) => {
                if (cancelled) return;
                const data = response.data || {};
                setTeamsBonusEnabled(Boolean(data.integration_enabled));
                if (data.integration_enabled) {
                    const cardValue = data.linked ? (data.public_number || '') : '';
                    setFormData((prev) => ({ ...prev, teams_bonus_card: cardValue }));
                    // Baseline после загрузки карты — иначе «пустая→MR-…» всегда считалась бы изменением,
                    // а чужой autofill email/password не должен уезжать вместе с картой.
                    setBaselineForm((prev) => ({ ...prev, teams_bonus_card: cardValue }));
                }
            })
            .catch(() => {
                if (!cancelled) {
                    setTeamsBonusEnabled(false);
                }
            })
            .finally(() => {
                if (!cancelled) {
                    setTeamsCardLoading(false);
                }
            });
        return () => {
            cancelled = true;
        };
    }, [user.id]);

    const handleChange = (e) => {
        const { name, value, type, checked } = e.target;
        setFormData(prev => ({ ...prev, [name]: type === 'checkbox' ? checked : value }));
    };

    const handleSave = (e) => {
        e.preventDefault();
        const payload = pickChangedAdminUserPayload(formData, baselineForm, canGrantAdmin);
        if (!teamsBonusEnabled) {
            delete payload.teams_bonus_card;
        }
        if (Object.keys(payload).length === 0) {
            showAlert('Нет изменений для сохранения.', 'info');
            return;
        }
        onSave(user.id, payload);
    };

   // --- ИЗМЕНЕНИЕ: Логика кнопки теперь соответствует анонимизации ---
    const handleDelete = async () => {
        const isConfirmed = await confirm(
            'Анонимизация пользователя',
            `Вы уверены, что хотите анонимизировать пользователя ${user.first_name}? Его личные данные будут стерты, но история транзакций останется. Это действие необратимо.`
        );
        if (isConfirmed) {
            onDelete(user.id); // Вызываем новую функцию
        }
    };

    const handleBlockToggle = async () => {
        const newStatus = user.status === 'blocked' ? 'approved' : 'blocked';
        const actionText = newStatus === 'blocked' ? 'разблокировать' : 'заблокировать';
        const isConfirmed = await confirm(
            'Изменение статуса',
            `Вы уверены, что хотите ${actionText} пользователя ${user.first_name}?`
        );
        if (isConfirmed) {
            // Только статус — без остальных полей формы (защита от autofill).
            onSave(user.id, { status: newStatus });
        }
    };

    const handleChangePassword = async () => {
        const trimmedPassword = String(newPassword || '').trim();
        if (!trimmedPassword || trimmedPassword.length < 6) {
            showAlert('Пароль должен содержать минимум 6 символов', 'error');
            return;
        }
        // Показываем сам пароль в подтверждении — сразу видно, если браузер подставил ваш.
        const isConfirmed = await confirm(
            'Изменение пароля',
            `Установить пароль «${trimmedPassword}» пользователю ${user.first_name}?\n\nЕсли это ваш личный пароль из автозаполнения браузера — нажмите «Отмена» и введите другой.`
        );
        if (isConfirmed) {
            onChangePassword(user.id, trimmedPassword);
            setNewPassword('');
            setShowPasswordChange(false);
        }
    };

    const handleDeletePassword = async () => {
        const isConfirmed = await confirm(
            'Удаление пароля',
            `Вы уверены, что хотите удалить пароль пользователя ${user.first_name}? Вход через браузер будет отключен.`
        );
        if (isConfirmed) {
            onDeletePassword(user.id);
        }
    };

    /**
     * Сброс email отдельным запросом — без остальных полей формы и без autofill.
     */
    async function handleClearEmail() {
        const currentEmail = (user.email || formData.email || '').trim();
        if (!currentEmail) {
            showAlert('Email уже пустой.', 'info');
            return;
        }
        const isConfirmed = await confirm(
            'Сбросить email',
            `Убрать email «${currentEmail}» у пользователя ${user.first_name}?`
        );
        if (!isConfirmed) {
            return;
        }
        setFormData((prev) => ({ ...prev, email: '' }));
        setBaselineForm((prev) => ({ ...prev, email: '' }));
        onSave(user.id, { email: null });
    }

    return (
        <div className={userManagerStyles.modalBackdrop} onClick={onClose}>
            <div className={userManagerStyles.modalContent} onClick={e => e.stopPropagation()}>
                <button onClick={onClose} className={userManagerStyles.closeButton}><FaTimes /></button>

                <h2>Редактирование: {user.first_name} {user.last_name}</h2>
                <p className={userManagerStyles.userIdLine}>
                    ID сотрудника: <strong>{user.id}</strong>
                </p>
                <form onSubmit={handleSave} autoComplete="off">
                    <div className={userManagerStyles.formGrid}>
                        <input name="first_name" value={formData.first_name || ''} onChange={handleChange} placeholder="Имя" className={styles.input} autoComplete="off" />
                        <input name="last_name" value={formData.last_name || ''} onChange={handleChange} placeholder="Фамилия" className={styles.input} autoComplete="off" />
                        <input name="department" value={formData.department || ''} onChange={handleChange} placeholder="Подразделение" className={styles.input} autoComplete="off" />
                        <input name="position" value={formData.position || ''} onChange={handleChange} placeholder="Должность" className={styles.input} autoComplete="off" />
                        <input type="tel" name="phone_number" value={formData.phone_number || ''} onChange={handleChange} placeholder="Номер телефона" className={styles.input} autoComplete="off" />
                        <input
                            type="email"
                            name="email"
                            value={formData.email || ''}
                            onChange={handleChange}
                            placeholder="Email (при наличии)"
                            className={styles.input}
                            autoComplete="off"
                            readOnly
                            onFocus={(event) => event.currentTarget.removeAttribute('readOnly')}
                            data-lpignore="true"
                            data-1p-ignore="true"
                        />
                        <input type="text" name="date_of_birth" value={formData.date_of_birth || ''} onChange={handleChange} placeholder="Дата (ДД.ММ.ГГГГ)" className={styles.input} autoComplete="off" />
                        <input type="number" name="balance" value={formData.balance || 0} onChange={handleChange} placeholder="Баланс" className={styles.input} autoComplete="off" />
                        <input type="number" name="tickets" value={formData.tickets || 0} onChange={handleChange} placeholder="Билеты" className={styles.input} autoComplete="off" />
                        <input type="number" name="ticket_parts" value={formData.ticket_parts || 0} onChange={handleChange} placeholder="Части билетов" className={styles.input} autoComplete="off" />
                        <select name="status" value={formData.status} onChange={handleChange} className={styles.select}>
                            <option value="approved">Активен</option>
                            <option value="blocked">Заблокирован</option>
                        </select>

                        {teamsBonusEnabled && (
                            <>
                                <div style={{ gridColumn: '1 / -1', borderTop: '2px solid #ddd', marginTop: '10px', paddingTop: '15px' }}>
                                    <h3 style={{ marginTop: 0, marginBottom: '8px', fontSize: '16px', color: '#666' }}>
                                        Карта Teams Bonus
                                    </h3>
                                    <p style={{ margin: '0 0 12px', fontSize: '13px', color: '#777', lineHeight: 1.45 }}>
                                        ID Спасибо: <strong>{user.id}</strong>. Укажите номер карты Teams (например MR-00813).
                                        Очистите поле и сохраните, чтобы снять привязку.
                                    </p>
                                </div>
                                <input
                                    type="text"
                                    name="teams_bonus_card"
                                    value={formData.teams_bonus_card || ''}
                                    onChange={handleChange}
                                    placeholder={teamsCardLoading ? 'Загрузка…' : 'MR-00000 или short code'}
                                    className={styles.input}
                                    style={{ gridColumn: '1 / -1' }}
                                    disabled={teamsCardLoading}
                                    autoComplete="off"
                                />
                            </>
                        )}
                        
                        {/* Разделитель для учетных данных */}
                        <div style={{ gridColumn: '1 / -1', borderTop: '2px solid #ddd', marginTop: '10px', paddingTop: '15px' }}>
                            <h3 style={{ marginTop: 0, marginBottom: '15px', fontSize: '16px', color: '#666' }}>Учетные данные для входа через браузер</h3>
                        </div>
                        
                        <input 
                            type="text" 
                            name="login" 
                            value={formData.login || ''} 
                            onChange={handleChange} 
                            placeholder="Логин (минимум 3 символа)" 
                            className={styles.input}
                            minLength={3}
                            autoComplete="off"
                            readOnly
                            onFocus={(event) => event.currentTarget.removeAttribute('readOnly')}
                            data-lpignore="true"
                            data-1p-ignore="true"
                        />
                        <p style={{ gridColumn: '1 / -1', margin: 0, fontSize: '12px', color: '#888' }}>
                            Пароль меняется только кнопкой «Изменить пароль» ниже — не через общее «Сохранить».
                        </p>
                        <label style={{ display: 'flex', alignItems: 'center', gap: '10px', cursor: 'pointer', gridColumn: '1 / -1' }}>
                            <input
                                type="checkbox"
                                name="browser_auth_enabled"
                                checked={formData.browser_auth_enabled || false}
                                onChange={handleChange}
                                style={{ width: '18px', height: '18px', cursor: 'pointer' }}
                            />
                            <span>Включить вход через браузер (автоматически включается при наличии логина и пароля)</span>
                        </label>
                        <label style={{ display: 'flex', alignItems: 'center', gap: '10px', cursor: 'pointer', gridColumn: '1 / -1' }}>
                            <input
                                type="checkbox"
                                name="can_publish_feed_posts"
                                checked={formData.can_publish_feed_posts || false}
                                onChange={handleChange}
                                style={{ width: '18px', height: '18px', cursor: 'pointer' }}
                            />
                            <span>Может писать новости в ленте</span>
                        </label>
                        {canGrantAdmin && (
                            <label style={{ display: 'flex', alignItems: 'center', gap: '10px', cursor: 'pointer', gridColumn: '1 / -1' }}>
                                <input
                                    type="checkbox"
                                    name="is_admin"
                                    checked={formData.is_admin || false}
                                    onChange={handleChange}
                                    style={{ width: '18px', height: '18px', cursor: 'pointer' }}
                                />
                                <span>Режим администратора</span>
                            </label>
                        )}
                        {user.login && (
                            <div style={{ gridColumn: '1 / -1', fontSize: '12px', color: '#666', fontStyle: 'italic' }}>
                                💡 Текущий логин в БД: <strong>{user.login}</strong>
                            </div>
                        )}
                        {(user.email || formData.email) && (
                            <div style={{ gridColumn: '1 / -1', display: 'flex', flexWrap: 'wrap', gap: '10px', alignItems: 'center', fontSize: '12px', color: '#666', fontStyle: 'italic' }}>
                                <span>
                                    ✉️ Email в БД: <strong>{user.email || '—'}</strong>
                                    {formData.email && formData.email !== (user.email || '') ? (
                                        <> (в форме сейчас: <strong>{formData.email}</strong>)</>
                                    ) : null}
                                </span>
                                <button
                                    type="button"
                                    onClick={() => {
                                        void handleClearEmail();
                                    }}
                                    className={`${userManagerStyles.modalButton} ${userManagerStyles.buttonRed}`}
                                    style={{ padding: '6px 10px', fontSize: '12px' }}
                                >
                                    Сбросить email
                                </button>
                            </div>
                        )}
                        {user.password_plain && (
                            <div style={{ gridColumn: '1 / -1', fontSize: '12px', color: '#666', fontStyle: 'italic', marginTop: '5px' }}>
                                🔑 Текущий пароль в БД: <strong style={{ fontFamily: 'monospace', backgroundColor: '#f0f0f0', padding: '2px 6px', borderRadius: '3px' }}>{user.password_plain}</strong>
                            </div>
                        )}
                        {!user.password_plain && user.login && (
                            <div style={{ gridColumn: '1 / -1', fontSize: '12px', color: '#999', fontStyle: 'italic', marginTop: '5px' }}>
                                ⚠️ Пароль не установлен
                            </div>
                        )}
                        
                        {/* Кнопки управления паролем */}
                        <div style={{ gridColumn: '1 / -1', display: 'flex', gap: '10px', marginTop: '10px' }}>
                            <button 
                                type="button" 
                                onClick={() => {
                                    setNewPassword('');
                                    setShowPasswordChange(!showPasswordChange);
                                }}
                                className={`${userManagerStyles.modalButton} ${styles.buttonGreen}`}
                                style={{ flex: 1 }}
                            >
                                <FaKey /> {showPasswordChange ? 'Отменить изменение' : 'Изменить пароль'}
                            </button>
                            {user.password_plain && (
                                <button 
                                    type="button" 
                                    onClick={handleDeletePassword}
                                    className={`${userManagerStyles.modalButton} ${userManagerStyles.buttonRed}`}
                                    style={{ flex: 1 }}
                                >
                                    <FaTrash /> Удалить пароль
                                </button>
                            )}
                        </div>
                        
                        {showPasswordChange && (
                            <div style={{ gridColumn: '1 / -1', display: 'flex', flexDirection: 'column', gap: '8px', marginTop: '10px' }}>
                                <p style={{ margin: 0, fontSize: '12px', color: '#888' }}>
                                    Поле обычным текстом — чтобы браузер не подставлял ваш пароль. Перед записью покажем его в подтверждении.
                                </p>
                                <div style={{ display: 'flex', gap: '10px', alignItems: 'center' }}>
                                    <input 
                                        type="text"
                                        name={`admin-set-password-${user.id}`}
                                        value={newPassword} 
                                        onChange={(e) => setNewPassword(e.target.value)} 
                                        placeholder="Новый пароль сотрудника (минимум 6 символов)" 
                                        className={styles.input}
                                        style={{ flex: 1 }}
                                        minLength={6}
                                        autoComplete="off"
                                        data-lpignore="true"
                                        data-1p-ignore="true"
                                        data-form-type="other"
                                    />
                                    <button 
                                        type="button" 
                                        onClick={handleChangePassword}
                                        className={`${userManagerStyles.modalButton} ${styles.buttonGreen}`}
                                    >
                                        Сохранить
                                    </button>
                                </div>
                            </div>
                        )}
                    </div>
                    <div className={userManagerStyles.modalActions}>
                        <button type="submit" className={`${userManagerStyles.modalButton} ${styles.buttonGreen}`}>Сохранить</button>
                        <button type="button" onClick={handleBlockToggle} className={`${userManagerStyles.modalButton} ${userManagerStyles.buttonYellow}`}>
                            {user.status === 'blocked' ? 'Разблокировать' : 'Заблокировать'}
                        </button>
                        <button type="button" onClick={handleDelete} className={`${userManagerStyles.modalButton} ${userManagerStyles.buttonRed}`}>Удалить</button>
                        <button type="button" onClick={onClose} className={`${userManagerStyles.modalButton} ${styles.buttonGrey}`}>Отмена</button>
                    </div>
                </form>
            </div>
        </div>
    );
}


// Основной компонент
function UserManager({ canGrantAdmin = false }) {
    const { showAlert } = useModalAlert();
    const [allUsers, setAllUsers] = useState([]);
    const [view, setView] = useState('active');
    const [searchQuery, setSearchQuery] = useState('');
    const [editingUser, setEditingUser] = useState(null);
    const [loading, setLoading] = useState(true);
    const [message, setMessage] = useState('');
    // --- ИЗМЕНЕНИЕ: Добавляем состояние для кнопки экспорта ---
    const [isExporting, setIsExporting] = useState(false);

    useEffect(() => {
        fetchUsers();
    }, []);

    useEffect(() => {
        function refreshUsersOnFocus() {
            fetchUsers({ silent: true });
        }
        window.addEventListener('focus', refreshUsersOnFocus);
        return () => window.removeEventListener('focus', refreshUsersOnFocus);
    }, []);

    /**
     * Загружает список пользователей для админки.
     * @param {{ silent?: boolean }} [options] - silent: без индикатора полной загрузки.
     */
    async function fetchUsers(options = {}) {
        const silent = Boolean(options.silent);
        if (!silent) {
            setLoading(true);
        }
        try {
            const response = await adminGetAllUsers();
            const cleanedUsers = response.data.filter(user => user && user.id && user.status !== 'deleted');
            setAllUsers(cleanedUsers);
        } catch (error) {
            if (!silent) {
                showAlert('Ошибка загрузки пользователей.', 'error');
            }
        } finally {
            if (!silent) {
                setLoading(false);
            }
        }
    }

    /**
     * Проверяет, подходит ли пользователь под строку поиска в админке.
     */
    function userMatchesAdminSearch(user, query) {
        const haystacks = [
            user.first_name,
            user.last_name,
            user.username,
            user.login,
            user.email,
            user.phone_number,
            user.department,
            user.position,
            user.id != null ? String(user.id) : '',
        ];
        return haystacks.some((value) => (value || '').toLowerCase().includes(query));
    }

    const handleSaveUser = async (userId, userData) => {
        // Пароль из общей формы больше не принимаем (защита от autofill менеджера паролей).
        const dataToSend = { ...userData };
        delete dataToSend.password;

        if (Object.prototype.hasOwnProperty.call(dataToSend, 'date_of_birth')) {
            const dateParts = String(dataToSend.date_of_birth || '').split('.');
            let apiDate = null;
            if (dateParts.length === 3) {
                apiDate = `${dateParts[2]}-${dateParts[1]}-${dateParts[0]}`;
            }
            dataToSend.date_of_birth = apiDate;
        }

        // Пустой email — явно сброс в null на бэкенде (только если поле реально отправили)
        if (dataToSend.email !== undefined && String(dataToSend.email).trim() === '') {
            dataToSend.email = null;
        }

        if (Object.keys(dataToSend).length === 0) {
            showAlert('Нет изменений для сохранения.', 'info');
            return;
        }

        try {
            await adminUpdateUser(userId, dataToSend);
            showAlert('Данные пользователя обновлены.', 'success');
            setEditingUser(null);
            fetchUsers();
        } catch (error) {
            const errorMsg = error.response?.data?.detail || 'Произошла ошибка при сохранении.';
            showAlert(errorMsg, 'error');
        }
    };

    // --- ИЗМЕНЕНИЕ: Новая функция для анонимизации ---
    const handleDeleteUser = async (userId) => {
        try {
            await adminDeleteUser(userId);
            showAlert('Пользователь успешно анонимизирован.', 'success');
            setEditingUser(null);
            fetchUsers();
        } catch (error) {
             showAlert(error.response?.data?.detail || 'Ошибка при анонимизации.', 'error');
        }
    };

    const handleChangePassword = async (userId, newPassword) => {
        try {
            await adminChangeUserPassword(userId, newPassword);
            showAlert('Пароль успешно изменен.', 'success');
            fetchUsers();
            // Обновляем редактируемого пользователя, если он открыт
            if (editingUser && editingUser.id === userId) {
                const updatedUsers = await adminGetAllUsers();
                const updatedUser = updatedUsers.data.find(u => u.id === userId);
                if (updatedUser) {
                    setEditingUser(updatedUser);
                }
            }
        } catch (error) {
            showAlert(error.response?.data?.detail || 'Ошибка при изменении пароля.', 'error');
        }
    };

    const handleDeletePassword = async (userId) => {
        try {
            await adminDeleteUserPassword(userId);
            showAlert('Пароль успешно удален. Вход через браузер отключен.', 'success');
            fetchUsers();
            // Обновляем редактируемого пользователя, если он открыт
            if (editingUser && editingUser.id === userId) {
                const updatedUsers = await adminGetAllUsers();
                const updatedUser = updatedUsers.data.find(u => u.id === userId);
                if (updatedUser) {
                    setEditingUser(updatedUser);
                }
            }
        } catch (error) {
            showAlert(error.response?.data?.detail || 'Ошибка при удалении пароля.', 'error');
        }
    };
    
    const filteredUsers = useMemo(() => {
        const targetStatus = view === 'blocked' ? 'blocked' : 'approved';
        let users = allUsers.filter(user => user.status === targetStatus);

        if (searchQuery.length > 1) {
            const lowercasedQuery = searchQuery.toLowerCase();
            users = users.filter((user) => userMatchesAdminSearch(user, lowercasedQuery));
        }
        return users;
    }, [allUsers, view, searchQuery]);

    // --- ИЗМЕНЕНИЕ: Добавляем функцию для экспорта ---
    const handleExport = async () => {
        setIsExporting(true);
        try {
            const response = await exportAllUsers();
            await downloadExcelBlob(response, `all_users_${new Date().toISOString().slice(0, 10)}.xlsx`);
        } catch (err) {
            console.error('Ошибка при экспорте пользователей:', err);
            showAlert(err.message || 'Не удалось скачать отчет.', 'error');
        } finally {
            setIsExporting(false);
        }
    };

    if (loading) return <p>Загрузка пользователей...</p>;

    return (
        <>
            {editingUser && (
                <EditUserModal 
                    key={editingUser.id}
                    user={editingUser}
                    canGrantAdmin={canGrantAdmin}
                    onClose={() => setEditingUser(null)} 
                    onSave={handleSaveUser}
                    onDelete={handleDeleteUser}
                    onChangePassword={handleChangePassword}
                    onDeletePassword={handleDeletePassword}
                />
            )}
            
            {/* --- ИЗМЕНЕНИЕ: Добавляем div-обертку для заголовка и кнопки --- */}
            <div className={userManagerStyles.header}>
                <h2>Управление пользователями</h2>
                <button
                    className={userManagerStyles.exportButton}
                    onClick={handleExport}
                    disabled={isExporting}
                >
                    <FaDownload />
                    {isExporting ? 'Экспорт...' : 'Скачать список'}
                </button>
            </div>

            <div className={styles.card}>
                <h2>Поиск сотрудников</h2>
                <input
                    type="text"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Имя, фамилия, логин, email, телефон, ID..."
                    className={styles.input}
                />
            </div>

            <div className={styles.tabs}>
                <button onClick={() => setView('active')} className={view === 'active' ? styles.tabActive : styles.tab}>Активные</button>
                <button onClick={() => setView('blocked')} className={view === 'blocked' ? styles.tabActive : styles.tab}>Заблокированные</button>
            </div>

            <div className={styles.card}>
                {message && <p className={styles.message}>{message}</p>}
                <div className={userManagerStyles.userList}>
                    {filteredUsers.map(user => (
                        <div key={user.id} className={userManagerStyles.userItem}>
                            <div className={userManagerStyles.userInfo}>
                                <strong>{user.first_name} {user.last_name}</strong>
                                <span>ID: {user.id} · @{user.username || '...'} | {user.position}</span>
                                {user.login && (
                                    <span style={{ fontSize: '12px', color: '#888', marginTop: '4px' }}>
                                        Логин: <strong>{user.login}</strong>
                                        {user.password_plain && (
                                            <> | Пароль: <strong style={{ fontFamily: 'monospace' }}>{user.password_plain}</strong></>
                                        )}
                                        {!user.password_plain && user.login && (
                                            <> | <span style={{ color: '#e74c3c' }}>Пароль не установлен</span></>
                                        )}
                                    </span>
                                )}
                            </div>
                            <div className={userManagerStyles.userStats}>
                                <span>Спасибок: {user.balance}</span>
                                <span>Билетов: {user.tickets} ({user.ticket_parts}/2)</span>
                            </div>
                            <div className={userManagerStyles.userActions}>
                                <button onClick={() => setEditingUser(user)} className={`${styles.buttonSmall} ${userManagerStyles.iconButton}`}>
                                    <FaPencilAlt />
                                </button>
                            </div>
                        </div>
                    ))}
                </div>
            </div>
        </>
    );
}

export default UserManager;
