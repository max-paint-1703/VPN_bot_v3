import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from telegram import Update, User, Message, Chat
from telegram.ext import ContextTypes
import bot

# Мокаем объекты Telegram
def create_update(user_id=12345, username="testuser", full_name="Test User"):
    user = User(id=user_id, first_name=full_name, is_bot=False)
    message = Message(
        message_id=1, 
        date=None, 
        chat=Chat(id=1, type="private"), 
        from_user=user, 
        text="/start"
    )
    return Update(update_id=1, message=message)

@pytest.mark.asyncio
async def test_start_command():
    """Проверяем команду /start"""
    update = create_update()
    context = MagicMock()
    
    await bot.start(update, context)
    
    # Проверяем, что отправлено сообщение с правильным текстом
    context.bot.send_message.assert_called_once()
    args = context.bot.send_message.call_args[1]
    assert "Привет, Test User!" in args['text']
    assert "Запросить конфиг" in args['reply_markup'].inline_keyboard[0][0].text

@pytest.mark.asyncio
async def test_request_config():
    """Проверяем запрос конфига"""
    update = create_update()
    context = MagicMock()
    
    # Сначала запускаем /start
    await bot.start(update, context)
    
    # Сбрасываем моки
    context.reset_mock()
    
    # Эмулируем нажатие кнопки
    update.callback_query = MagicMock()
    update.callback_query.answer = AsyncMock()
    update.callback_query.from_user = User(id=12345, first_name="Test User", is_bot=False)
    
    await bot.request_config(update, context)
    
    # Проверяем, что отправлен запрос ФИО
    context.bot.send_message.assert_called_once()
    args = context.bot.send_message.call_args[1]
    assert "Введите ваше ФИО" in args['text']

@pytest.mark.asyncio
async def test_get_fio():
    """Проверяем получение ФИО"""
    update = create_update()
    context = MagicMock()
    context.user_data = {}
    
    # Эмулируем сообщение с ФИО
    update.message.text = "Иванов Иван Иванович"
    
    result = await bot.get_fio(update, context)
    
    # Проверяем, что ФИО сохранено
    assert context.user_data['full_name'] == "Иванов Иван Иванович"
    # Проверяем переход к следующему шагу
    assert result == bot.ORG

@patch('bot.check_configs')
@pytest.mark.asyncio
async def test_get_org(mock_check_configs):
    """Проверяем получение организации"""
    # Настраиваем мок для доступных конфигов
    mock_check_configs.return_value = ["config1.conf", "config2.conf"]
    
    update = create_update()
    context = MagicMock()
    context.user_data = {'full_name': 'Test User'}
    
    # Эмулируем сообщение с организацией
    update.message.text = "Test Organization"
    update.message.reply_text = AsyncMock()
    
    # Мокаем отправку сообщения администратору
    context.bot.send_message = AsyncMock()
    
    result = await bot.get_org(update, context)
    
    # Проверяем, что запрос добавлен в pending_requests
    assert 12345 in bot.pending_requests
    # Проверяем переход к концу диалога
    assert result == bot.ConversationHandler.END