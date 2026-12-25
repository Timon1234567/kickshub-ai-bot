import asyncio
import hashlib
import json
import os
import re
import time
import aiohttp
from aiogram import Bot, Dispatcher, types
from aiogram.filters import CommandStart
from dotenv import load_dotenv
from openai import AsyncOpenAI

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")
AI_API_KEY = os.getenv("AI_API_KEY")
GOOGLE_SHEET_URL = os.getenv("GOOGLE_SHEET_URL")

ai_client = AsyncOpenAI(
    api_key=AI_API_KEY,
    base_url="https://api.groq.com/openai/v1",
)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

CATALOG = {
    "Nike Air Force 1 White": {40, 41, 42, 43, 44},
    "Adidas Campus 00s Black": {38, 39, 41, 42},
    "New Balance 530 Silver": {40, 42, 43},
}

recent_orders: dict[str, float] = {}
DEDUP_TTL_SEC = 180

SYSTEM_PROMPT = """
Ты — вежливый и опытный ИИ-менеджер интернет-магазина кроссовок 'KicksHub'.
Твоя задача: проконсультировать клиента, помочь с выбором и довести до оформления заказа.

Ассортимент в наличии:
1. Nike Air Force 1 White — 4200 грн (размеры: 40, 41, 42, 43, 44)
2. Adidas Campus 00s Black — 3900 грн (размеры: 38, 39, 41, 42)
3. New Balance 530 Silver — 4500 грн (размеры: 40, 42, 43)

Условия магазина:
- Доставка: Новая Почта (1-2 дня), оплата при получении (наложенный платеж) или на карту.
- Обмен и возврат: в течение 14 дней без проблем.

Правила общения:
- Отвечай кратко, по делу, дружелюбно, используй 1-2 уместных эмодзи.
- Не выдумывай модели и размеры, которых нет в списке выше.
- Когда клиент выбрал модель и размер, попроси его написать Имя, Телефон и Город/Отделение Новой Почты для передачи заказа менеджеру.
- Не используй разметку Markdown (звёздочки **, решётки #, нижнее подчёркивание _), пиши только обычным текстом.
- Как только клиент прислал ВСЕ данные для заказа (модель и размер, Имя, Телефон, Город/Отделение Новой Почты), подтверди, что заказ принят, и ОБЯЗАТЕЛЬНО добавь в самом конце своего сообщения служебный блок строго в таком формате:
[ORDER]{"name": "Имя", "phone": "Телефон", "product": "Модель и размер", "delivery": "Город и отделение"}[/ORDER]
"""

user_histories = {}


def normalize_phone(raw_phone: str) -> str | None:
    digits = re.sub(r"\D", "", raw_phone or "")
    if len(digits) == 10 and digits.startswith("0"):
        return f"+38{digits}"
    if len(digits) == 12 and digits.startswith("380"):
        return f"+{digits}"
    if 10 <= len(digits) <= 15:
        return f"+{digits}"
    return None


def validate_order(order_data: dict) -> tuple[bool, str, str]:
    name = (order_data.get("name") or "").strip()
    phone = normalize_phone(order_data.get("phone") or "")
    product = (order_data.get("product") or "").strip()
    delivery = (order_data.get("delivery") or "").strip()

    if len(name) < 2:
        return False, "Подскажите, пожалуйста, ваше имя.", ""
    if not phone:
        return False, "Номер телефона выглядит некорректно — пришлите его в формате 0991234567.", ""
    if len(delivery) < 4:
        return False, "Укажите, пожалуйста, город и номер отделения Новой Почты.", ""

    product_lower = product.lower()
    matched_model = None
    for model_name in CATALOG:
        if model_name.lower() in product_lower:
            matched_model = model_name
            break

    if not matched_model:
        return False, "Не удалось сверить модель с наличием. Уточните, пожалуйста, модель и размер.", ""

    size_match = re.search(r"\b(3[7-9]|4[0-5])\b", product)
    if not size_match or int(size_match.group(1)) not in CATALOG[matched_model]:
        sizes = ", ".join(map(str, sorted(CATALOG[matched_model])))
        return False, f"Для {matched_model} сейчас доступны размеры: {sizes}. Какой выбираем?", ""

    return True, "", phone


def is_duplicate_order(user_id: int, phone: str, product: str) -> bool:
    now = time.time()
    expired = [k for k, ts in recent_orders.items() if now - ts > DEDUP_TTL_SEC]
    for k in expired:
        del recent_orders[k]

    key = hashlib.sha256(f"{user_id}:{phone}:{product.strip().lower()}".encode()).hexdigest()
    if key in recent_orders:
        return True
    recent_orders[key] = now
    return False


async def save_order_to_sheet(order_data: dict, telegram_user: str):
    if not GOOGLE_SHEET_URL:
        print("GOOGLE_SHEET_URL не задан в .env!")
        return False

    order_data["telegram"] = telegram_user
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(GOOGLE_SHEET_URL, json=order_data) as resp:
                result = await resp.text()
                print("Ответ от Google Таблицы:", resp.status, result)
                return resp.status == 200
    except Exception as e:
        print("Ошибка отправки в Google Таблицу:", e)
        return False


@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    user_id = message.from_user.id
    user_histories[user_id] = [{"role": "system", "content": SYSTEM_PROMPT}]
    await message.answer(
        "Привет! 👋 Я виртуальный помощник магазина KicksHub. "
        "Подскажу по наличию моделей, помогу подобрать размер или оформлю заказ. Что ищешь?"
    )


@dp.message()
async def handle_message(message: types.Message):
    user_id = message.from_user.id
    if user_id not in user_histories:
        user_histories[user_id] = [{"role": "system", "content": SYSTEM_PROMPT}]

    user_histories[user_id].append({"role": "user", "content": message.text})

    if len(user_histories[user_id]) > 11:
        user_histories[user_id] = [user_histories[user_id][0]] + user_histories[user_id][-10:]

    await bot.send_chat_action(chat_id=message.chat.id, action="typing")

    try:
        response = await ai_client.chat.completions.create(
            model="openai/gpt-oss-20b",
            messages=user_histories[user_id],
            temperature=0.5,
        )
        reply = response.choices[0].message.content
        user_histories[user_id].append({"role": "assistant", "content": reply})

        match = re.search(r"\[ORDER\](.*?)\[/ORDER\]", reply, re.DOTALL)
        if match:
            json_str = match.group(1).strip()
            clean_reply = re.sub(r"\[ORDER\].*?\[/ORDER\]", "", reply, flags=re.DOTALL).strip()
            try:
                order_data = json.loads(json_str)
                ok, reason, phone = validate_order(order_data)
                if not ok:
                    await message.answer(reason)
                    return

                product = (order_data.get("product") or "").strip()
                if is_duplicate_order(user_id, phone, product):
                    await message.answer("Заявка уже принята и передана менеджеру, дублировать не нужно.")
                    return

                order_data["phone"] = phone
                tg_username = f"@{message.from_user.username}" if message.from_user.username else str(user_id)
                await save_order_to_sheet(order_data, tg_username)
            except json.JSONDecodeError as e:
                print("Не удалось распарсить JSON заказа:", e)
            await message.answer(clean_reply)
        else:
            await message.answer(reply)

    except Exception as e:
        await message.answer(f"Техническая заминка, попробуй еще раз. (Ошибка: {e})")


async def main():
    print("Бот запущен и готов к работе!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())