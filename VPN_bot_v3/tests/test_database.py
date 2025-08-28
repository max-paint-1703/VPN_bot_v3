import os
import sqlite3
import pytest
from unittest.mock import patch
import database

# Создаем временную БД для тестов
TEST_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'test_issued.db')

@pytest.fixture(autouse=True)
def setup_and_teardown():
    """Создаем тестовую БД перед тестами и удаляем после"""
    # Сохраняем оригинальный путь к БД
    original_db_path = database.DB_PATH
    database.DB_PATH = TEST_DB_PATH
    
    # Удаляем старую тестовую БД, если существует
    if os.path.exists(TEST_DB_PATH):
        os.remove(TEST_DB_PATH)
    
    # Инициализируем БД
    database.init_db()
    
    yield
    
    # Восстанавливаем путь и удаляем тестовую БД
    database.DB_PATH = original_db_path
    if os.path.exists(TEST_DB_PATH):
        os.remove(TEST_DB_PATH)

def test_init_db_creates_table():
    """Проверяем, что таблица создается при инициализации"""
    conn = sqlite3.connect(TEST_DB_PATH)
    c = conn.cursor()
    c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='issued_configs'")
    assert c.fetchone() is not None
    conn.close()

def test_add_issued_config():
    """Проверяем добавление конфига в БД"""
    database.add_issued_config(
        user_id=12345,
        username="testuser",
        full_name="Test User",
        organization="Test Org",
        config_file="test.conf",
        server="germany"
    )
    
    conn = sqlite3.connect(TEST_DB_PATH)
    c = conn.cursor()
    c.execute("SELECT * FROM issued_configs WHERE user_id=12345")
    result = c.fetchone()
    conn.close()
    
    assert result is not None
    assert result[1] == 12345  # user_id
    assert result[4] == "Test Org"  # organization
    assert result[8] == "germany"  # server

def test_pending_requests_table():
    """Проверяем работу с таблицей pending_requests"""
    # Сначала инициализируем новую таблицу
    conn = sqlite3.connect(TEST_DB_PATH)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS pending_requests (
                 user_id INTEGER PRIMARY KEY,
                 full_name TEXT NOT NULL,
                 organization TEXT NOT NULL,
                 config_file TEXT NOT NULL,
                 server TEXT NOT NULL,
                 request_time DATETIME NOT NULL)''')
    conn.commit()
    conn.close()
    
    # Добавляем тестовый запрос
    database.add_pending_request(
        user_id=67890,
        full_name="Pending User",
        organization="Pending Org",
        config_file="pending.conf",
        server="netherlands"
    )
    
    # Проверяем, что запрос добавлен
    request = database.get_pending_request(67890)
    assert request is not None
    assert request[1] == "Pending User"
    
    # Проверяем удаление
    database.delete_pending_request(67890)
    assert database.get_pending_request(67890) is None