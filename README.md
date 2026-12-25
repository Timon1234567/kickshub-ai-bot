# KicksHub AI Sales Assistant

Telegram-бот-консультант для магазина кроссовок KicksHub (`aiogram`, Groq API `openai/gpt-oss-20b`).

## Возможности
- Консультация по наличию моделей и размеров без выдумок.
- Проверка заказа (нормализация телефона, сверка каталога, антидубль).
- Запись заявок в Google Sheets через Apps Script Web App.

## Запуск
1. Установите зависимости: `pip install -r requirements.txt`
2. Заполните `.env` по образцу `.env.example`
3. Запустите: `python bot.py`