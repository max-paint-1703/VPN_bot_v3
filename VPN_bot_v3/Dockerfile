FROM python:3.11-slim

WORKDIR /app

# Установка системных зависимостей
RUN apt-get update && apt-get install -y \
    libsqlite3-dev \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Копирование requirements.txt и установка зависимостей
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Копирование остальных файлов
COPY . .

# Создание необходимых директорий
RUN mkdir -p /app/configs/germany/available /app/configs/germany/used \
    /app/configs/netherlands/available /app/configs/netherlands/used \
    /app/data /app/videos /app/tests

# Устанавливаем права доступа
RUN chmod -R 755 /app

# Удаляем .env, если он вдруг попал в контейнер
RUN if [ -f .env ]; then echo "⚠️ ВНИМАНИЕ: .env найден! Удаляю..."; rm .env; fi

CMD ["python", "bot.py"]