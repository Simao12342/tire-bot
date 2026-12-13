import random
import re
import pandas as pd
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import CommandHandler, CallbackQueryHandler, ContextTypes

# Корисний контент для перерви (маркування та факти)
TIRE_FACTS = [
    "💡 **Індекс швидкості:** літера `T` означає до 190 км/год, `H` — до 210 км/год, `V` — до 240 км/год, `W` — до 270 км/год.",
    "💡 **Дата виробництва (DOT):** чотири цифри в овалі на боковині, наприклад `3426` — це 34-й тиждень 2026 року.",
    "💡 **Маркування XL (Extra Load):** посилена боковина та каркас, що витримують вищий тиск і навантаження порівняно зі стандартною шиною того ж розміру.",
    "💡 **3PMSF (сніжинка в горі з трьома піками):** офіційне підтвердження, що шина пройшла випробування на снігу, на відміну від базового маркування `M+S`.",
    "💡 **Правило зберігання:** шини без дисків рекомендується зберігати вертикально і провертати раз на 3–4 тижні, щоб уникнути деформації протектора.",
    "💡 **Асиметричний протектор:** при монтажі обов'язково перевіряйте написи `OUTSIDE` (зовнішня сторона) та `INSIDE` (внутрішня).",
    "💡 **Висота профілю:** у розмірі `205/55 R16` число `55` — це не міліметри, а відсоток від ширини (55% від 205 мм ≈ 112,75 мм)."
]

def _load_tires_for_quiz(get_worksheet_func):
    """Завантажує актуальні позиції з Google Таблиці для вікторини."""
    try:
        sheet = get_worksheet_func()
        data = sheet.get_all_values()
        rows = data[3:]
        df = pd.DataFrame(rows, columns=["pallet", "code", "size", "name", "qty"])
        df = df.dropna(subset=["code", "name"])
        df["code"] = df["code"].astype(str).str.split('.').str[0].str.strip()
        df["pallet"] = df["pallet"].astype(str).str.strip()
        df["name"] = df["name"].astype(str).str.strip()
        df = df[(df["code"].str.len() >= 6) & (df["name"].str.len() > 3)]
        return df.to_dict("records")
    except Exception as e:
        print(f"⚠️ Помилка завантаження даних для вікторини: {e}")
        return []

def _build_quiz_message(records):
    """Генерує одне запитання вікторини з 4 варіантами відповіді."""
    if len(records) < 4:
        return None, None

    target = random.choice(records)
    mode = random.choice(["code", "pallet"])

    if mode == "code":
        question_text = (
            "🎯 **Шинна вікторина: Вгадай артикул**\n\n"
            f"Який артикул має позиція:\n"
            f"🛞 *{target['name']}* ({target['size']})?"
        )
        correct_answer = target["code"]
        pool = list({r["code"] for r in records if r["code"] != correct_answer})
    else:
        question_text = (
            "📍 **Шинна вікторина: Вгадай палету**\n\n"
            f"На якій палеті знаходиться:\n"
            f"🛞 *{target['name']}*\n"
            f"🏷 Артикул: `{target['code']}`?"
        )
        correct_answer = target["pallet"]
        pool = list({r["pallet"] for r in records if r["pallet"] != correct_answer and r["pallet"] != ""})

    if len(pool) < 3:
        return None, None

    wrong_options = random.sample(pool, 3)
    options = wrong_options + [correct_answer]
    random.shuffle(options)

    keyboard = []
    row = []
    for opt in options:
        is_right = "1" if opt == correct_answer else "0"
        # Зберігаємо правильну відповідь у callback_data (до 64 байт)
        cb_data = f"qz_{is_right}_{correct_answer[:20]}"
        label = f"Палета №{opt}" if mode == "pallet" else opt
        row.append(InlineKeyboardButton(label, callback_data=cb_data))
        if len(row) == 2:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)

    keyboard.append([
        InlineKeyboardButton("💡 Авто-факт", callback_data="qz_fact"),
        InlineKeyboardButton("➡️ Наступне питання", callback_data="qz_next")
    ])

    return question_text, InlineKeyboardMarkup(keyboard)

def register_pause_handlers(app, get_worksheet_func):
    """Реєструє команду /game та кнопки вікторини в основному додатку."""

    async def game_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
        records = _load_tires_for_quiz(get_worksheet_func)
        text, markup = _build_quiz_message(records)
        if not text:
            fact = random.choice(TIRE_FACTS)
            await update.message.reply_text(
                f"☕ **Пауза на складі**\n\n{fact}",
                parse_mode="Markdown"
            )
            return
        await update.message.reply_text(text, parse_mode="Markdown", reply_markup=markup)

    async def quiz_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        data = query.data

        if data == "qz_fact":
            await query.answer()
            fact = random.choice(TIRE_FACTS)
            markup = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("💡 Ще факт", callback_data="qz_fact"),
                    InlineKeyboardButton("🎯 До вікторини", callback_data="qz_next")
                ]
            ])
            await query.edit_message_text(
                text=f"☕ **Корисно на перерві**\n\n{fact}",
                parse_mode="Markdown",
                reply_markup=markup
            )
            return

        if data == "qz_next":
            await query.answer("Генерую питання...")
            records = _load_tires_for_quiz(get_worksheet_func)
            text, markup = _build_quiz_message(records)
            if text:
                await query.edit_message_text(text=text, parse_mode="Markdown", reply_markup=markup)
            return

        if data.startswith("qz_"):
            parts = data.split("_", 2)
            is_right = parts[1] == "1"
            correct_val = parts[2] if len(parts) > 2 else ""

            if is_right:
                await query.answer("✅ Точно в ціль!", show_alert=False)
                status_line = f"\n\n✅ **Правильно!** Відповідь: `{correct_val}`"
            else:
                await query.answer(f"❌ Ні, правильно: {correct_val}", show_alert=True)
                status_line = f"\n\n❌ **Помилка!** Правильна відповідь: `{correct_val}`"

            original_text = query.message.text or ""
            if "Правильно!" not in original_text and "Помилка!" not in original_text:
                markup = InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton("💡 Авто-факт", callback_data="qz_fact"),
                        InlineKeyboardButton("➡️ Наступне питання", callback_data="qz_next")
                    ]
                ])
                await query.edit_message_text(
                    text=original_text + status_line,
                    parse_mode="Markdown",
                    reply_markup=markup
                )

    app.add_handler(CommandHandler("game", game_command))
    # Важливо: реєструємо перед загальним CallbackQueryHandler з патерном ^qz_
    app.add_handler(CallbackQueryHandler(quiz_callback, pattern="^qz_"))
