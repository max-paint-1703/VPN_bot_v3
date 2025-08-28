import os
import shutil
import logging
import json
import asyncio
from datetime import datetime, timedelta
from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ParseMode
)
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
    CallbackQueryHandler,
    ConversationHandler,
    CallbackContext
)
import database as db
from prometheus_client import start_http_server, Counter, Gauge, Summary

# Настройка метрик Prometheus
CONFIGS_ISSUED = Counter('configs_issued_total', 'Total configs issued', ['server'])
PENDING_REQUESTS = Gauge('pending_requests', 'Number of pending config requests')
CONFIGS_AVAILABLE = Gauge('configs_available', 'Available configs per server', ['server'])
REQUEST_LATENCY = Summary('request_latency_seconds', 'Latency of config requests')

# Запускаем HTTP-сервер для Prometheus на порту 8001
start_http_server(8001)
logger = logging.getLogger(__name__)

# Состояния для ConversationHandler
FIO, ORG = range(2)
GRANT_ADMIN = range(1)
SPAM_MESSAGE = range(1)

# Глобальные структуры данных - теперь только для кэширования
# Основные данные хранятся в БД
pending_requests = {}

# Функции для работы с секретами Docker
def get_secret(secret_name):
    """Получение секрета из Docker Secrets"""
    try:
        with open(f'/run/secrets/{secret_name}', 'r') as f:
            return f.read().strip()
    except FileNotFoundError:
        logger.error(f"Secret {secret_name} not found in /run/secrets/")
        return None
    except Exception as e:
        logger.error(f"Error reading secret {secret_name}: {e}")
        return None

# Загрузка секретов
TOKEN = get_secret('bot_token')
ADMIN_ID = int(get_secret('admin_id')) if get_secret('admin_id') else None

if not TOKEN or not ADMIN_ID:
    logger.critical("Critical error: Missing required secrets (TOKEN or ADMIN_ID)")
    raise SystemExit("Missing required secrets. Check your Docker Secrets configuration.")

# Пути к директориям
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_DIRS = {
    'germany': os.path.join(BASE_DIR, 'configs', 'germany'),
    'netherlands': os.path.join(BASE_DIR, 'configs', 'netherlands')
}
LOG_FILE = os.path.join(BASE_DIR, 'data', 'bot.log')
ADMINS_FILE = os.path.join(BASE_DIR, 'data', 'admins.txt')
INSTRUCTIONS_FILE = os.path.join(BASE_DIR, 'data', 'instructions.json')
VIDEO_DIR = os.path.join(BASE_DIR, 'videos')

# Настройка логирования
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO,
    filename=LOG_FILE
)

# Функции для работы с администраторами
def init_admins():
    """Инициализация файла администраторов"""
    try:
        if not os.path.exists(ADMINS_FILE):
            with open(ADMINS_FILE, 'w') as f:
                f.write(str(ADMIN_ID) + '\n')
            logger.info("Файл администраторов создан")
    except Exception as e:
        logger.error(f"Ошибка инициализации файла администраторов: {e}")

def is_admin(user_id):
    """Проверка, является ли пользователь администратором"""
    try:
        if not os.path.exists(ADMINS_FILE):
            return False
            
        with open(ADMINS_FILE, 'r') as f:
            admins = [line.strip() for line in f.readlines()]
            return str(user_id) in admins
    except Exception as e:
        logger.error(f"Ошибка проверки прав администратора: {e}")
        return False

def add_admin(user_id):
    """Добавление администратора"""
    try:
        if is_admin(user_id):
            return False
            
        with open(ADMINS_FILE, 'a') as f:
            f.write(str(user_id) + '\n')
        logger.info(f"Добавлен администратор: {user_id}")
        return True
    except Exception as e:
        logger.error(f"Ошибка добавления администратора: {e}")
        return False

def check_configs(server):
    """Проверка наличия доступных конфигов для указанного сервера"""
    server_dir = CONFIG_DIRS.get(server)
    if not server_dir or not os.path.exists(server_dir):
        os.makedirs(os.path.join(server_dir, 'available'), exist_ok=True)
        os.makedirs(os.path.join(server_dir, 'used'), exist_ok=True)
        return []
    
    available_dir = os.path.join(server_dir, 'available')
    configs = [f for f in os.listdir(available_dir) if f.endswith('.conf')]
    CONFIGS_AVAILABLE.labels(server=server).set(len(configs))  # Обновляем метрику
    logger.info(f"Доступно конфигов на сервере {server}: {len(configs)}")
    return configs

def check_all_configs():
    """Проверка количества конфигов на всех серверах"""
    results = {}
    for server in CONFIG_DIRS.keys():
        results[server] = len(check_configs(server))
    return results

def init_instructions():
    """Инициализация файла с инструкциями с актуальными данными из WireGuard.com"""
    default_instructions = {
        "windows": {
            "text": "📱 Установка WireGuard на Windows:\n\n"
                    "1. Скачайте установщик с официального сайта:\n"
                    "   [Download Windows Installer](https://www.wireguard.com/install/)\n"
                    "2. Запустите установщик и следуйте инструкциям\n"
                    "3. После установки откройте приложение WireGuard\n"
                    "4. Нажмите '+' → 'Add empty tunnel' → 'Save'\n"
                    "5. Импортируйте полученный конфиг через 'File' → 'Import tunnel(s) from file'\n"
                    "6. Активируйте подключение, нажав на 'Activate'\n\n"
                    "🌐 Подробнее: https://www.wireguard.com/install/",
            "video": "windows_tutorial.mp4"
        },
        "ios": {
            "text": "📱 Установка WireGuard на iOS:\n\n"
                    "1. Установите приложение из App Store:\n"
                    "   [WireGuard для iOS](https://apps.apple.com/us/app/wireguard/id1440600747)\n"
                    "2. Откройте приложение\n"
                    "3. Нажмите '+' в правом верхнем углу\n"
                    "4. Выберите 'Create from file or archive'\n"
                    "5. Найдите и выберите полученный конфиг-файл\n"
                    "6. Нажмите на созданный профиль и активируйте переключатель\n\n"
                    "💡 Совет: Чтобы приложение работало в фоне, включите 'Auto-Connect' в настройках профиля\n\n"
                    "🌐 Подробнее: https://www.wireguard.com/install/",
            "video": "ios_tutorial.mp4"
        },
        "android": {
            "text": "📱 Установка WireGuard на Android:\n\n"
                    "1. Установите приложение из Google Play:\n"
                    "   [WireGuard для Android](https://play.google.com/store/apps/details?id=com.wireguard.android)\n"
                    "   Или скачайте APK напрямую:\n"
                    "   [Download APK File](https://www.wireguard.com/install/)\n"
                    "2. Откройте приложение\n"
                    "3. Нажмите '+' в правом нижнем углу\n"
                    "4. Выберите 'Create from file'\n"
                    "5. Найдите и выберите полученный конфиг-файл\n"
                    "6. Нажмите на созданный профиль и активируйте переключатель\n\n"
                    "💡 Совет: В настройках приложения включите 'Always-on VPN' для постоянного подключения\n\n"
                    "🌐 Подробнее: https://www.wireguard.com/install/",
            "video": "android_tutorial.mp4"
        },
        "linux": {
            "text": "🐧 Установка WireGuard на Linux:\n\n"
                    "Выберите вашу дистрибутив:\n\n"
                    "🔹 Ubuntu/Debian:\n"
                    "```\n"
                    "sudo apt install wireguard\n"
                    "```\n\n"
                    "🔹 Fedora:\n"
                    "```\n"
                    "sudo dnf install wireguard-tools\n"
                    "```\n\n"
                    "🔹 Arch:\n"
                    "```\n"
                    "sudo pacman -S wireguard-tools\n"
                    "```\n\n"
                    "🔹 CentOS 8:\n"
                    "```\n"
                    "sudo yum install elrepo-release epel-release\n"
                    "sudo yum install kmod-wireguard wireguard-tools\n"
                    "```\n\n"
                    "🔹 RHEL 8:\n"
                    "```\n"
                    "sudo yum install https://dl.fedoraproject.org/pub/epel/epel-release-latest-8.noarch.rpm https://www.elrepo.org/elrepo-release-8.el8.elrepo.noarch.rpm\n"
                    "sudo yum install kmod-wireguard wireguard-tools\n"
                    "```\n\n"
                    "После установки:\n"
                    "1. Поместите конфиг в /etc/wireguard/\n"
                    "2. Активируйте соединение: `sudo wg-quick up имя_конфига`\n"
                    "3. Для автозапуска: `sudo systemctl enable wg-quick@имя_конфига`\n\n"
                    "🌐 Подробнее: https://www.wireguard.com/install/",
            "video": "linux_tutorial.mp4"
        },
        "macos": {
            "text": "🍏 Установка WireGuard на macOS:\n\n"
                    "Есть два способа установки:\n\n"
                    "🔹 Через App Store:\n"
                    "1. Установите приложение из App Store:\n"
                    "   [WireGuard для macOS](https://apps.apple.com/us/app/wireguard/id1451685025)\n"
                    "2. Откройте приложение\n"
                    "3. Нажмите '+' → 'Add empty tunnel' → 'Save'\n"
                    "4. Импортируйте полученный конфиг через 'File' → 'Import tunnel(s) from file'\n"
                    "5. Активируйте подключение, нажав на 'Activate'\n\n"
                    "🔹 Через Homebrew (для CLI):\n"
                    "```\n"
                    "brew install wireguard-tools\n"
                    "```\n\n"
                    "После установки через Homebrew:\n"
                    "1. Поместите конфиг в /usr/local/etc/wireguard/\n"
                    "2. Запустите: `sudo wg-quick up имя_конфига`\n\n"
                    "💡 Совет: Для автозапуска создайте launchd-агент\n\n"
                    "🌐 Подробнее: https://www.wireguard.com/install/",
            "video": "macos_tutorial.mp4"
        },
        "freebsd": {
            "text": "🔵 Установка WireGuard на FreeBSD:\n\n"
                    "1. Установите пакет WireGuard:\n"
                    "```\n"
                    "pkg install wireguard\n"
                    "```\n\n"
                    "2. Включите модуль ядра:\n"
                    "```\n"
                    "kldload wg\n"
                    "```\n\n"
                    "3. Чтобы модуль загружался автоматически при загрузке системы, добавьте в /etc/loader.conf:\n"
                    "```\n"
                    "wg_load=\"YES\"\n"
                    "```\n\n"
                    "4. Настройте конфигурацию в /usr/local/etc/wireguard/\n\n"
                    "5. Запустите интерфейс:\n"
                    "```\n"
                    "wg-quick up имя_конфига\n"
                    "```\n\n"
                    "6. Для автозапуска добавьте в /etc/rc.conf:\n"
                    "```\n"
                    "wireguard_enable=\"YES\"\n"
                    "wireguard_interfaces=\"имя_интерфейса\"\n"
                    "```\n\n"
                    "🌐 Подробнее: https://www.wireguard.com/install/",
            "video": ""
        },
        "openbsd": {
            "text": "🟢 Установка WireGuard на OpenBSD:\n\n"
                    "1. Установите пакет WireGuard:\n"
                    "```\n"
                    "pkg_add wireguard-tools\n"
                    "```\n\n"
                    "2. Настройте конфигурацию в /etc/wireguard/\n\n"
                    "3. Запустите интерфейс:\n"
                    "```\n"
                    "doas wg-quick up имя_конфига\n"
                    "```\n\n"
                    "4. Для автозапуска создайте файл /etc/hostname.wg0 с содержимым:\n"
                    "```\n"
                    "up\n"
                    "!\`doas wg-quick up /etc/wireguard/имя_конфига\`\n"
                    "```\n\n"
                    "5. Примените изменения:\n"
                    "```\n"
                    "doas sh /etc/netstart wg0\n"
                    "```\n\n"
                    "🌐 Подробнее: https://www.wireguard.com/install/",
            "video": ""
        },
        "android_termux": {
            "text": "📱 Установка WireGuard в Termux на Android:\n\n"
                    "1. Установите Termux из Google Play или F-Droid\n\n"
                    "2. В Termux выполните:\n"
                    "```\n"
                    "pkg update\n"
                    "pkg install wireguard-tools\n"
                    "```\n\n"
                    "3. Создайте конфигурационный файл:\n"
                    "```\n"
                    "mkdir -p ~/.config/wireguard\n"
                    "nano ~/.config/wireguard/имя_конфига.conf\n"
                    "```\n\n"
                    "4. Вставьте содержимое полученного конфига\n\n"
                    "5. Запустите WireGuard:\n"
                    "```\n"
                    "wg-quick up имя_конфига\n"
                    "```\n\n"
                    "⚠️ Внимание: Для работы WireGuard в Termux требуется root-доступ или Android 10+\n\n"
                    "🌐 Подробнее: https://www.wireguard.com/install/",
            "video": ""
        },
        "oracle_linux": {
            "text": "🟠 Установка WireGuard на Oracle Linux 8:\n\n"
                    "1. Включите репозиторий UEKR6:\n"
                    "```\n"
                    "yum install oraclelinux-developer-release-el8\n"
                    "yum-config-manager --disable ol8_developer\n"
                    "yum-config-manager --enable ol8_developer_UEKR6\n"
                    "yum-config-manager --save --setopt=ol8_developer_UEKR6.includepkgs='wireguard-tools*'\n"
                    "```\n\n"
                    "2. Установите WireGuard:\n"
                    "```\n"
                    "yum install wireguard-tools\n"
                    "```\n\n"
                    "3. Настройте конфигурацию в /etc/wireguard/\n\n"
                    "4. Запустите интерфейс:\n"
                    "```\n"
                    "wg-quick up имя_конфига\n"
                    "```\n\n"
                    "5. Для автозапуска:\n"
                    "```\n"
                    "systemctl enable wg-quick@имя_конфига\n"
                    "```\n\n"
                    "🌐 Подробнее: https://www.wireguard.com/install/",
            "video": ""
        },
        "centos": {
            "text": "⚪ Установка WireGuard на CentOS 8:\n\n"
                    "Есть несколько методов установки:\n\n"
                    "🔹 Метод 1: Использование kernel-plus (рекомендуется):\n"
                    "```\n"
                    "yum install yum-utils epel-release\n"
                    "yum-config-manager --setopt=centosplus.includepkgs=\"kernel-plus, kernel-plus-*\" --setopt=centosplus.enabled=1 --save\n"
                    "sed -e 's/^DEFAULTKERNEL=kernel-core$/DEFAULTKERNEL=kernel-plus-core/' -i /etc/sysconfig/kernel\n"
                    "yum install kernel-plus wireguard-tools\n"
                    "reboot\n"
                    "```\n\n"
                    "🔹 Метод 2: Использование ELRepo:\n"
                    "```\n"
                    "yum install elrepo-release epel-release\n"
                    "yum install kmod-wireguard wireguard-tools\n"
                    "```\n\n"
                    "🔹 Метод 3: Использование DKMS (для нестандартных ядер):\n"
                    "```\n"
                    "yum install epel-release\n"
                    "yum config-manager --set-enabled PowerTools\n"
                    "yum copr enable jdoss/wireguard\n"
                    "yum install wireguard-dkms wireguard-tools\n"
                    "```\n\n"
                    "После установки:\n"
                    "1. Поместите конфиг в /etc/wireguard/\n"
                    "2. Активируйте соединение: `wg-quick up имя_конфига`\n"
                    "3. Для автозапуска: `systemctl enable wg-quick@имя_конфига`\n\n"
                    "🌐 Подробнее: https://www.wireguard.com/install/",
            "video": ""
        },
        "rhel": {
            "text": "🔴 Установка WireGuard на Red Hat Enterprise Linux 8:\n\n"
                    "Есть два основных метода установки:\n\n"
                    "🔹 Метод 1: Использование ELRepo (рекомендуется):\n"
                    "```\n"
                    "yum install https://dl.fedoraproject.org/pub/epel/epel-release-latest-8.noarch.rpm https://www.elrepo.org/elrepo-release-8.el8.elrepo.noarch.rpm\n"
                    "yum install kmod-wireguard wireguard-tools\n"
                    "```\n\n"
                    "🔹 Метод 2: Использование DKMS (для нестандартных ядер):\n"
                    "```\n"
                    "yum install https://dl.fedoraproject.org/pub/epel/epel-release-latest-8.noarch.rpm\n"
                    "subscription-manager repos --enable codeready-builder-for-rhel-8-$(arch)-rpms\n"
                    "yum copr enable jdoss/wireguard\n"
                    "yum install wireguard-dkms wireguard-tools\n"
                    "```\n\n"
                    "После установки:\n"
                    "1. Поместите конфиг в /etc/wireguard/\n"
                    "2. Активируйте соединение: `wg-quick up имя_конфига`\n"
                    "3. Для автозапуска: `systemctl enable wg-quick@имя_конфига`\n\n"
                    "🌐 Подробнее: https://www.wireguard.com/install/",
            "video": ""
        }
    }
    
    try:
        if not os.path.exists(INSTRUCTIONS_FILE):
            with open(INSTRUCTIONS_FILE, 'w', encoding='utf-8') as f:
                json.dump(default_instructions, f, ensure_ascii=False, indent=4)
            logger.info("Файл инструкций создан")
    except Exception as e:
        logger.error(f"Ошибка инициализации файла инструкций: {e}")

def get_instructions():
    """Получение инструкций из файла"""
    try:
        with open(INSTRUCTIONS_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"Ошибка чтения файла инструкций: {e}")
        return {}

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка команды /start"""
    user = update.message.from_user
    logger.info(f"Пользователь {user.id} запустил бота")
    
    keyboard = [[InlineKeyboardButton("🔑 Запросить конфиг", callback_data='request_config')]]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await update.message.reply_text(
        f"Привет, {user.first_name}!\n"
        "Я бот для выдачи конфигураций WireGuard VPN\n\n"
        "⚠️ Для работы бота необходимо:\n"
        "1. Начать приватный чат со мной (@KaratVpn_bot)\n"
        "2. Не блокировать бота\n\n"
        "ℹ️ Используйте /help для получения инструкций по установке",
        reply_markup=reply_markup
    )

async def request_config(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка запроса конфига"""
    if update.callback_query:
        query = update.callback_query
        await query.answer()
        user = query.from_user
        await context.bot.send_message(chat_id=user.id, text="Введите ваше ФИО:")
    else:
        user = update.message.from_user
        await update.message.reply_text("Введите ваше ФИО:")
    
    return FIO

async def get_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик команды /get"""
    return await request_config(update, context)

async def get_fio(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Получение ФИО от пользователя"""
    user = update.message.from_user
    context.user_data['full_name'] = update.message.text
    await update.message.reply_text("Введите вашу организацию:")
    return ORG

async def get_org(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Получение организации от пользователя и отправка запроса администратору"""
    user = update.message.from_user
    organization = update.message.text
    full_name = context.user_data['full_name']
    
    # Проверяем доступность конфигов на серверах
    configs_germany = check_configs('germany')
    configs_netherlands = check_configs('netherlands')
    
    if not configs_germany and not configs_netherlands:
        await update.message.reply_text("⚠️ Все ключи временно закончились. Администратор уведомлен.")
        await notify_admin(context, "⚠️ ВНИМАНИЕ! Закончились доступные конфиги на всех серверах!")
        return ConversationHandler.END
    
    # Выбираем первый доступный конфиг (приоритет у Германии)
    server = 'germany' if configs_germany else 'netherlands'
    config_file = configs_germany[0] if configs_germany else configs_netherlands[0]
    
    # Сохраняем запрос в БД вместо памяти
    db.add_pending_request(
        user_id=user.id,
        full_name=full_name,
        organization=organization,
        config_file=config_file,
        server=server
    )
    
    # Обновляем кэш для быстрого доступа
    pending_requests[user.id] = {
        'config_file': config_file,
        'full_name': full_name,
        'organization': organization,
        'server': server
    }
    
    username = f"@{user.username}" if user.username else "нет username"
    request_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    
    # Формируем сообщение для администратора
    admin_message = (
        f"🆕 Новый запрос конфига:\n"
        f"👤 Имя: {user.full_name}\n"
        f"📌 Username: {username}\n"
        f"🆔 ID: {user.id}\n"
        f"🏢 Организация: {organization}\n"
        f"👨‍💼 ФИО: {full_name}\n"
        f"🕒 Время: {request_time}\n"
        f"📁 Файл: {config_file}\n\n"
        f"📍 Выберите сервер:"
    )
    
    # Создаем клавиатуру с кнопками выбора сервера
    keyboard = []
    row = []
    
    # Добавляем кнопки для серверов с доступными конфигами
    if configs_germany:
        row.append(InlineKeyboardButton("🇩🇪 Германия", callback_data=f"server_germany_{user.id}"))
    if configs_netherlands:
        row.append(InlineKeyboardButton("🇳🇱 Нидерланды", callback_data=f"server_netherlands_{user.id}"))
    
    if row:
        keyboard.append(row)
    
    # Добавляем кнопку отказа
    keyboard.append([InlineKeyboardButton("❌ Отказать", callback_data=f"reject_{user.id}")])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    try:
        await context.bot.send_message(
            chat_id=ADMIN_ID,
            text=admin_message,
            reply_markup=reply_markup
        )
        await update.message.reply_text("✅ Ваш запрос отправлен администратору. Ожидайте решения.")
    except Exception as e:
        logger.error(f"Ошибка отправки сообщения администратору: {e}")
        await update.message.reply_text("⚠️ Ошибка при обработке запроса. Попробуйте позже.")
    
    return ConversationHandler.END

async def handle_server_selection(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка выбора сервера администратором"""
    query = update.callback_query
    await query.answer()
    
    try:
        # Парсим данные из callback
        data_parts = query.data.split('_')
        server = data_parts[1]
        user_id = int(data_parts[2])
        
        # Пытаемся получить запрос из кэша, если нет — ищем в БД
        request_data = pending_requests.get(user_id)
        if not request_data:
            db_request = db.get_pending_request(user_id)
            if not db_request:
                await query.edit_message_text("⚠️ Запрос не найден или уже обработан")
                return
            
            # Форматируем данные из БД
            request_data = {
                'config_file': db_request[3],
                'full_name': db_request[1],
                'organization': db_request[2],
                'server': db_request[4]
            }
        
        config_file = request_data['config_file']
        full_name = request_data['full_name']
        organization = request_data['organization']
        
        # Проверяем доступность конфигов на выбранном сервере
        available_configs = check_configs(server)
        if config_file not in available_configs:
            await query.edit_message_text(f"⚠️ Конфиг {config_file} больше не доступен на сервере {server}")
            return
        
        # Формируем пути к файлам
        src_path = os.path.join(CONFIG_DIRS[server], 'available', config_file)
        dest_path = os.path.join(CONFIG_DIRS[server], 'used', config_file)
        
        try:
            # Отправка конфига пользователю
            with open(src_path, 'rb') as file:
                await context.bot.send_document(
                    chat_id=user_id,
                    document=file,
                    caption=f"✅ Ваш конфиг: {config_file}\n"
                            f"📍 Сервер: {'Германия' if server == 'germany' else 'Нидерланды'}"
                )
            
            # Перемещение файла только после успешной отправки
            shutil.move(src_path, dest_path)
            
            # Запись в базу данных
            user_data = await context.bot.get_chat(user_id)
            username = user_data.username if user_data.username else None
            
            # Фиксируем время запроса для метрик
            with REQUEST_LATENCY.time():
                db.add_issued_config(user_id, username, full_name, organization, config_file, "standard", server)
                CONFIGS_ISSUED.labels(server=server).inc()  # Увеличиваем метрику
            
            # Удаляем запрос из БД и кэша
            db.delete_pending_request(user_id)
            if user_id in pending_requests:
                del pending_requests[user_id]
            
            # Уведомление администратора
            server_name = "Германия" if server == "germany" else "Нидерланды"
            await query.edit_message_text(
                f"✅ Конфиг {config_file} выдан пользователю ID: {user_id}\n"
                f"👤 ФИО: {full_name}\n"
                f"🏢 Организация: {organization}\n"
                f"📍 Сервер: {server_name}"
            )
            
            # Проверяем остатки конфигов и отправляем уведомление при необходимости
            remaining_configs = len(check_configs(server))
            if remaining_configs <= 3:
                await notify_admin(
                    context, 
                    f"⚠️ На сервере {server_name} осталось {remaining_configs} конфигов!"
                )
                
        except Exception as e:
            logger.error(f"Ошибка выдачи конфига {user_id}: {e}")
            await query.edit_message_text(f"🚫 Ошибка выдачи конфига: {e}")
    
    except Exception as e:
        logger.error(f"Ошибка в обработке выбора сервера: {e}")
        await query.edit_message_text("⚠️ Ошибка при обработке запроса")

async def handle_admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка действий администратора (отказ)"""
    query = update.callback_query
    await query.answer()
    
    try:
        data_parts = query.data.split('_')
        action = data_parts[0]
        user_id = int(data_parts[1])
        
        if action == "reject":
            try:
                await context.bot.send_message(
                    chat_id=user_id,
                    text="❌ Ваш запрос на получение конфига отклонён администратором"
                )
            except Exception as e:
                logger.error(f"Не удалось уведомить пользователя {user_id}: {e}")
            
            # Удаляем запрос из БД и кэша
            db.delete_pending_request(user_id)
            if user_id in pending_requests:
                del pending_requests[user_id]
            
            await query.edit_message_text(f"❌ Запрос пользователя ID: {user_id} отклонён")
    
    except Exception as e:
        logger.error(f"Ошибка в обработке callback: {e}")
        await query.edit_message_text("⚠️ Ошибка при обработке запроса")

async def remains(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Команда для проверки остатков конфигов"""
    if not is_admin(update.message.from_user.id):
        await update.message.reply_text("⚠️ Эта команда доступна только администратору")
        return
    
    config_counts = check_all_configs()
    
    message = "📊 Остатки конфигов:\n\n"
    for server, count in config_counts.items():
        server_name = "Германия" if server == "germany" else "Нидерланды"
        warning = " ⚠️" if count <= 3 else ""
        message += f"📍 {server_name}: {count} шт.{warning}\n"
    
    await update.message.reply_text(message)

async def spam_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Команда для начала рассылки"""
    if not is_admin(update.message.from_user.id):
        await update.message.reply_text("⚠️ Эта команда доступна только администратору")
        return
    
    await update.message.reply_text("Введите сообщение для рассылки:")
    return SPAM_MESSAGE

async def handle_spam_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка сообщения для рассылки"""
    message_text = update.message.text
    user = update.message.from_user
    
    # Получаем список уникальных пользователей
    unique_users = db.get_unique_users()
    
    if not unique_users:
        await update.message.reply_text("❌ Нет пользователей для рассылки")
        return ConversationHandler.END
    
    # Предпросмотр сообщения
    preview_message = (
        f"📨 Предпросмотр рассылки:\n\n"
        f"{message_text}\n\n"
        f"Получателей: {len(unique_users)}\n\n"
        f"Подтвердите отправку:"
    )
    
    keyboard = [
        [InlineKeyboardButton("✅ Отправить", callback_data="spam_confirm")],
        [InlineKeyboardButton("❌ Отменить", callback_data="spam_cancel")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await update.message.reply_text(preview_message, reply_markup=reply_markup)
    context.user_data['spam_message'] = message_text
    context.user_data['spam_users'] = unique_users
    
    return ConversationHandler.END

async def handle_spam_confirmation(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка подтверждения рассылки"""
    query = update.callback_query
    await query.answer()
    
    if query.data == "spam_cancel":
        await query.edit_message_text("❌ Рассылка отменена")
        return
    
    message_text = context.user_data.get('spam_message')
    users = context.user_data.get('spam_users', [])
    
    if not message_text or not users:
        await query.edit_message_text("❌ Ошибка: данные рассылки не найдены")
        return
    
    await query.edit_message_text("🔄 Начинаю рассылку...")
    
    success_count = 0
    fail_count = 0
    
    # Отправляем сообщения с задержкой
    for user_id, username in users:
        try:
            await context.bot.send_message(
                chat_id=user_id,
                text=message_text
            )
            success_count += 1
            # Задержка между сообщениями
            await asyncio.sleep(0.5)
        except Exception as e:
            logger.error(f"Ошибка отправки сообщения пользователю {user_id}: {e}")
            fail_count += 1
    
    # Отправляем отчет
    report_message = (
        f"📊 Рассылка завершена!\n\n"
        f"✓ Доставлено: {success_count}\n"
        f"✗ Не доставлено: {fail_count}\n"
        f"Всего получателей: {len(users)}"
    )
    
    await query.message.reply_text(report_message)

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Команда помощи с инструкциями"""
    keyboard = [
        [InlineKeyboardButton("🪟 Windows", callback_data="help_windows")],
        [InlineKeyboardButton("🍎 iOS", callback_data="help_ios")],
        [InlineKeyboardButton("🤖 Android", callback_data="help_android")],
        [InlineKeyboardButton("🐧 Linux", callback_data="help_linux")],
        [InlineKeyboardButton("🍏 macOS", callback_data="help_macos")],
        [InlineKeyboardButton("🔵 FreeBSD", callback_data="help_freebsd")],
        [InlineKeyboardButton("🟢 OpenBSD", callback_data="help_openbsd")],
        [InlineKeyboardButton("📱 Termux", callback_data="help_android_termux")],
        [InlineKeyboardButton("🟠 Oracle Linux", callback_data="help_oracle_linux")],
        [InlineKeyboardButton("⚪ CentOS", callback_data="help_centos")],
        [InlineKeyboardButton("🔴 RHEL", callback_data="help_rhel")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await update.message.reply_text(
        "ℹ️ Помощь по установке WireGuard\n\n"
        "WireGuard - современный VPN-протокол с высокой скоростью и безопасностью.\n\n"
        "Выберите вашу платформу:",
        reply_markup=reply_markup
    )

async def handle_help_selection(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка выбора платформы в помощи"""
    query = update.callback_query
    await query.answer()
    
    platform = query.data.split('_')[1]
    instructions = get_instructions()
    
    if platform not in instructions:
        await query.edit_message_text("❌ Инструкция для этой платформы не найдена")
        return
    
    instruction = instructions[platform]
    
    # Отправляем текстовую инструкцию
    await query.message.reply_text(
        instruction['text'],
        parse_mode=ParseMode.MARKDOWN,
        disable_web_page_preview=False
    )
    
    # Отправляем видеоинструкцию, если она есть
    if instruction['video']:
        video_path = os.path.join(VIDEO_DIR, instruction['video'])
        if os.path.exists(video_path):
            try:
                with open(video_path, 'rb') as video_file:
                    await query.message.reply_video(video=video_file, caption="🎥 Видеоинструкция")
            except Exception as e:
                logger.error(f"Ошибка отправки видео: {e}")
                await query.message.reply_text("❌ Ошибка отправки видеоинструкции")
        else:
            await query.message.reply_text("ℹ️ Видеоинструкция для этой платформы пока недоступна")
    else:
        await query.message.reply_text("ℹ️ Видеоинструкция для этой платформы пока недоступна")

async def notify_admin(context: ContextTypes.DEFAULT_TYPE, message: str):
    """Уведомление администратора"""
    try:
        await context.bot.send_message(
            chat_id=ADMIN_ID,
            text=message
        )
    except Exception as e:
        logger.error(f"Ошибка уведомления администратора: {e}")

async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Команда для администратора для управления инструкциями"""
    if not is_admin(update.message.from_user.id):
        await update.message.reply_text("⚠️ Эта команда доступна только администратору")
        return
    
    keyboard = [
        [InlineKeyboardButton("📝 Редактировать инструкции", callback_data="admin_edit_instructions")],
        [InlineKeyboardButton("📊 Статистика", callback_data="admin_stats")],
        [InlineKeyboardButton("➕ Добавить администратора", callback_data="admin_add_admin")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)
    
    await update.message.reply_text(
        "🛠️ Административная панель\n\n"
        "Выберите действие:",
        reply_markup=reply_markup
    )

async def handle_admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка выбора в админ-панели"""
    query = update.callback_query
    await query.answer()
    
    if query.data == "admin_edit_instructions":
        instructions = get_instructions()
        platforms = "\n".join([f"- {platform}" for platform in instructions.keys()])
        
        await query.message.reply_text(
            f"📝 Редактирование инструкций\n\n"
            f"Доступные платформы:\n{platforms}\n\n"
            f"Отправьте JSON с обновленными инструкциями в формате:\n"
            f"{{\n"
            f'  "platform": {{\n'
            f'    "text": "Текст инструкции",\n'
            f'    "video": "имя_видео.mp4"\n'
            f'  }}\n'
            f"}}\n\n"
            f"Текущие инструкции можно посмотреть в /admin",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🔙 Назад", callback_data="admin_back")
            ]])
        )
    elif query.data == "admin_stats":
        # Собираем статистику
        total_configs = db.count_issued_configs()
        pending_count = db.get_pending_requests_count()
        config_counts = check_all_configs()
        
        stats_message = (
            "📊 Статистика бота:\n\n"
            f"✅ Всего выдано конфигов: {total_configs}\n"
            f"⏳ Запросов в ожидании: {pending_count}\n\n"
            "Остатки конфигов:\n"
        )
        
        for server, count in config_counts.items():
            server_name = "Германия" if server == "germany" else "Нидерланды"
            stats_message += f"- {server_name}: {count} шт.\n"
        
        await query.message.reply_text(
            stats_message,
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🔙 Назад", callback_data="admin_back")
            ]])
        )
    elif query.data == "admin_add_admin":
        await query.message.reply_text(
            "Введите ID пользователя, которого нужно сделать администратором:",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🔙 Назад", callback_data="admin_back")
            ]])
        )
        return GRANT_ADMIN
    elif query.data == "admin_back":
        keyboard = [
            [InlineKeyboardButton("📝 Редактировать инструкции", callback_data="admin_edit_instructions")],
            [InlineKeyboardButton("📊 Статистика", callback_data="admin_stats")],
            [InlineKeyboardButton("➕ Добавить администратора", callback_data="admin_add_admin")]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        await query.edit_message_text(
            "🛠️ Административная панель\n\n"
            "Выберите действие:",
            reply_markup=reply_markup
        )

async def handle_grant_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка добавления администратора"""
    if not is_admin(update.message.from_user.id):
        return
    
    try:
        user_id = int(update.message.text)
        if add_admin(user_id):
            await update.message.reply_text(f"✅ Пользователь {user_id} добавлен как администратор")
        else:
            await update.message.reply_text(f"ℹ️ Пользователь {user_id} уже является администратором")
    except ValueError:
        await update.message.reply_text("❌ Ошибка: ID должен быть числом")
    
    # Возвращаемся в админ-панель
    return await admin_command(update, context)

async def edit_instructions(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка обновления инструкций"""
    if not is_admin(update.message.from_user.id):
        return
    
    try:
        new_instructions = json.loads(update.message.text)
        
        # Валидация структуры
        for platform, data in new_instructions.items():
            if not isinstance(data, dict) or 'text' not in data or 'video' not in data:
                raise ValueError(f"Неверный формат для платформы {platform}")
        
        # Сохраняем обновленные инструкции
        with open(INSTRUCTIONS_FILE, 'w', encoding='utf-8') as f:
            json.dump(new_instructions, f, ensure_ascii=False, indent=4)
        
        await update.message.reply_text("✅ Инструкции успешно обновлены!")
    except json.JSONDecodeError:
        await update.message.reply_text("❌ Ошибка: неверный JSON. Проверьте формат.")
    except Exception as e:
        await update.message.reply_text(f"❌ Ошибка обновления инструкций: {str(e)}")

async def health_check(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Эндпоинт для healthcheck"""
    # Проверяем базовые компоненты
    db_ok = os.path.exists(DB_PATH)
    configs_ok = bool(check_all_configs())
    
    if db_ok and configs_ok:
        await update.message.reply_text("OK")
    else:
        status = "DB: OK" if db_ok else "DB: FAIL"
        status += ", Configs: OK" if configs_ok else ", Configs: FAIL"
        await update.message.reply_text(f"FAIL: {status}", code=500)

def setup_health_server():
    """Запуск простого HTTP-сервера для healthcheck"""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    
    class HealthHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/health':
                # Проверяем базовые компоненты
                db_ok = os.path.exists(DB_PATH)
                configs_ok = bool(check_all_configs())
                
                if db_ok and configs_ok:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'OK')
                else:
                    self.send_response(500)
                    self.end_headers()
                    status = "DB: OK" if db_ok else "DB: FAIL"
                    status += ", Configs: OK" if configs_ok else ", Configs: FAIL"
                    self.wfile.write(f"FAIL: {status}".encode())
            else:
                self.send_response(404)
                self.end_headers()
    
    def run_server():
        server_address = ('', 8000)
        httpd = HTTPServer(server_address, HealthHandler)
        httpd.serve_forever()
    
    # Запускаем в отдельном потоке
    import threading
    thread = threading.Thread(target=run_server, daemon=True)
    thread.start()

def main():
    """Запуск бота"""
    # Инициализация файлов
    init_admins()
    init_instructions()
    
    # Создаем необходимые директории
    for server_dir in CONFIG_DIRS.values():
        os.makedirs(os.path.join(server_dir, 'available'), exist_ok=True)
        os.makedirs(os.path.join(server_dir, 'used'), exist_ok=True)
    os.makedirs(VIDEO_DIR, exist_ok=True)
    
    # Запускаем health-сервер
    setup_health_server()
    
    application = Application.builder().token(TOKEN).build()
    
    # Регистрация обработчиков
    conv_handler = ConversationHandler(
        entry_points=[
            CommandHandler('get', get_command),
            CallbackQueryHandler(request_config, pattern='^request_config$')
        ],
        states={
            FIO: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_fio)],
            ORG: [MessageHandler(filters.TEXT & ~filters.COMMAND, get_org)]
        },
        fallbacks=[CommandHandler('cancel', cancel)]
    )
    
    spam_handler = ConversationHandler(
        entry_points=[CommandHandler('spam', spam_command)],
        states={
            SPAM_MESSAGE: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_spam_message)]
        },
        fallbacks=[]
    )
    
    admin_handler = ConversationHandler(
        entry_points=[CommandHandler('admin', admin_command)],
        states={
            GRANT_ADMIN: [MessageHandler(filters.TEXT & ~filters.COMMAND, handle_grant_admin)]
        },
        fallbacks=[]
    )
    
    application.add_handler(conv_handler)
    application.add_handler(spam_handler)
    application.add_handler(admin_handler)
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("remains", remains))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("admin", admin_command))
    application.add_handler(CommandHandler("health", health_check))
    application.add_handler(CallbackQueryHandler(handle_server_selection, pattern='^server_'))
    application.add_handler(CallbackQueryHandler(handle_admin_callback, pattern='^reject_'))
    application.add_handler(CallbackQueryHandler(handle_spam_confirmation, pattern='^spam_'))
    application.add_handler(CallbackQueryHandler(handle_help_selection, pattern='^help_'))
    application.add_handler(CallbackQueryHandler(handle_admin_panel, pattern='^admin_'))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, edit_instructions))
    
    # Запуск бота
    logger.info("Бот запускается...")
    application.run_polling()

if __name__ == "__main__":
    main()