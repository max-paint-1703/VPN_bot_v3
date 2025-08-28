import sqlite3
import os
import logging
from datetime import datetime

# Настройка логирования
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'issued.db')

def init_db():
    """Инициализация базы данных с добавлением всех необходимых таблиц"""
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        
        # Проверяем существование таблицы issued_configs
        c.execute('''SELECT name FROM sqlite_master WHERE type='table' AND name='issued_configs' ''')
        table_exists = c.fetchone()
        
        if not table_exists:
            # Создаем таблицу issued_configs
            c.execute('''CREATE TABLE issued_configs (
                         id INTEGER PRIMARY KEY AUTOINCREMENT,
                         user_id INTEGER NOT NULL,
                         username TEXT,
                         full_name TEXT NOT NULL,
                         organization TEXT NOT NULL,
                         config_file TEXT NOT NULL,
                         issue_time DATETIME NOT NULL,
                         issue_type TEXT NOT NULL,
                         server TEXT NOT NULL)''')
            logger.info("Таблица issued_configs создана")
        else:
            # Проверяем структуру существующей таблицы
            c.execute("PRAGMA table_info(issued_configs)")
            columns = [col[1] for col in c.fetchall()]
            
            # Добавляем отсутствующие колонки
            if 'server' not in columns:
                c.execute("ALTER TABLE issued_configs ADD COLUMN server TEXT NOT NULL DEFAULT 'germany'")
                logger.info("Добавлена колонка server в таблицу issued_configs")
        
        # Проверяем существование таблицы pending_requests
        c.execute('''SELECT name FROM sqlite_master WHERE type='table' AND name='pending_requests' ''')
        table_exists = c.fetchone()
        
        if not table_exists:
            # Создаем таблицу pending_requests
            c.execute('''CREATE TABLE pending_requests (
                         user_id INTEGER PRIMARY KEY,
                         full_name TEXT NOT NULL,
                         organization TEXT NOT NULL,
                         config_file TEXT NOT NULL,
                         server TEXT NOT NULL,
                         request_time DATETIME NOT NULL)''')
            logger.info("Таблица pending_requests создана")
        
        conn.commit()
        logger.info("База данных инициализирована")
    except Exception as e:
        logger.error(f"Ошибка инициализации БД: {e}", exc_info=True)
    finally:
        if conn:
            conn.close()

def add_pending_request(user_id, full_name, organization, config_file, server="germany"):
    """Добавление запроса в таблицу pending_requests"""
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        request_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        c.execute('''INSERT OR REPLACE INTO pending_requests 
                     (user_id, full_name, organization, config_file, server, request_time) 
                     VALUES (?, ?, ?, ?, ?, ?)''',
                  (user_id, full_name, organization, config_file, server, request_time))
        conn.commit()
        logger.info(f"Добавлен запрос в pending_requests: {user_id}")
    except Exception as e:
        logger.error(f"Ошибка добавления запроса в pending_requests: {e}", exc_info=True)
    finally:
        if conn:
            conn.close()

def get_pending_request(user_id):
    """Получение запроса из таблицы pending_requests"""
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("SELECT * FROM pending_requests WHERE user_id = ?", (user_id,))
        result = c.fetchone()
        return result
    except Exception as e:
        logger.error(f"Ошибка получения запроса из pending_requests: {e}", exc_info=True)
        return None
    finally:
        if conn:
            conn.close()

def delete_pending_request(user_id):
    """Удаление запроса из таблицы pending_requests"""
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("DELETE FROM pending_requests WHERE user_id = ?", (user_id,))
        conn.commit()
        logger.info(f"Удален запрос из pending_requests: {user_id}")
    except Exception as e:
        logger.error(f"Ошибка удаления запроса из pending_requests: {e}", exc_info=True)
    finally:
        if conn:
            conn.close()

def add_issued_config(user_id, username, full_name, organization, config_file, issue_type="standard", server="germany"):
    """Добавление записи о выданном конфиге в базу данных"""
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        issue_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        c.execute('''INSERT INTO issued_configs 
                     (user_id, username, full_name, organization, config_file, issue_time, issue_type, server) 
                     VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                  (user_id, username, full_name, organization, config_file, issue_time, issue_type, server))
        conn.commit()
        logger.info(f"Добавлен конфиг в БД: {config_file} для {user_id}, сервер: {server}")
    except Exception as e:
        logger.error(f"Ошибка добавления записи в БД: {e}", exc_info=True)
    finally:
        if conn:
            conn.close()

def get_issued_configs(limit=5, offset=0):
    """Получение списка выданных конфигов"""
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("SELECT * FROM issued_configs ORDER BY issue_time DESC LIMIT ? OFFSET ?", (limit, offset))
        results = c.fetchall()
        logger.info(f"Получено записей из БД: {len(results)}")
        return results
    except Exception as e:
        logger.error(f"Ошибка получения записей из БД: {e}", exc_info=True)
        return []
    finally:
        if conn:
            conn.close()

def get_issued_config_by_id(record_id):
    """Получение записи по ID"""
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("SELECT * FROM issued_configs WHERE id = ?", (record_id,))
        result = c.fetchone()
        return result
    except Exception as e:
        logger.error(f"Ошибка получения записи по ID: {e}", exc_info=True)
        return None
    finally:
        if conn:
            conn.close()

def delete_issued_config(record_id):
    """Удаление записи из базы данных"""
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("DELETE FROM issued_configs WHERE id = ?", (record_id,))
        conn.commit()
        logger.info(f"Удалена запись #{record_id} из БД")
    except Exception as e:
        logger.error(f"Ошибка удаления записи из БД: {e}", exc_info=True)
    finally:
        if conn:
            conn.close()

def count_issued_configs():
    """Подсчет количества выданных конфигов"""
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM issued_configs")
        count = c.fetchone()[0]
        return count
    except Exception as e:
        logger.error(f"Ошибка подсчета записей в БД: {e}", exc_info=True)
        return 0
    finally:
        if conn:
            conn.close()

def get_unique_users():
    """Получение списка уникальных пользователей для рассылки"""
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("SELECT DISTINCT user_id, username FROM issued_configs WHERE username IS NOT NULL")
        results = c.fetchall()
        return results
    except Exception as e:
        logger.error(f"Ошибка получения уникальных пользователей: {e}", exc_info=True)
        return []
    finally:
        if conn:
            conn.close()

def get_pending_requests_count():
    """Подсчет количества запросов в ожидании"""
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM pending_requests")
        count = c.fetchone()[0]
        return count
    except Exception as e:
        logger.error(f"Ошибка подсчета запросов в ожидании: {e}", exc_info=True)
        return 0
    finally:
        if conn:
            conn.close()

# Инициализация БД при импорте
init_db()