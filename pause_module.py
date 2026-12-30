import random
import pandas as pd
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import CommandHandler, CallbackQueryHandler, ContextTypes

TIRE_FACTS = [
    "💡 **Індекс швидкості:** літера `T` — до 190 км/год, `H` — до 210 км/год, `V` — до 240 км/год.",
    "💡 **DOT:** останні 4 цифри — тиждень і рік випуску (напр., `3826` = 38-й тиждень 2026 року).",
    "💡 **XL:** посилена боковина та каркас для вищого навантаження.",
    "💡 **3PMSF:** офіційне підтвердження снігових тестів.",
]


def _load_tires_for_quiz(get_worksheet_func):
    try:
        sheet = get_worksheet_func()
        data = sheet.get_all_values()
        rows = data[3:]
        df = pd.DataFrame(rows, columns=["pallet", "code", "size", "name", "qty"])
        df["code"] = df["code"].astype(str).str.split(".").str[0].str.strip()
        df["pallet"] = df["pallet"].astype(str).str.strip()
        df["name"] = df["name"].astype(str).str.strip()
        df = df[(df["code"].str.len() >= 4) & (df["name"].str.len() > 2)]
        return df.to_dict("records")
    except Exception:
        return []


def _build_quiz_message(records):
    if len(records) < 4:
        return None, None
    target = random.choice(records)
    correct = target["code"]
    pool = list({r["code"] for r in records if r["code"] != correct})
    if len(pool) < 3:
        return None, None
    opts = random.sample(pool, 3) + [correct]
    random.shuffle(opts)
    kb = [[InlineKeyboardButton(o, callback_data=f"qz_{1 if o == correct else 0}_{correct[:20]}") for o in opts[:2]],
          [InlineKeyboardButton(o, callback_data=f"qz_{1 if o == correct else 0}_{correct[:20]}") for o in opts[2:]]]
    return f"🎯 Який артикул у позиції: *{target['name']}*?", InlineKeyboardMarkup(kb)


def register_pause_handlers(app, get_worksheet_func):
    async def game_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
        text, markup = _build_quiz_message(_load_tires_for_quiz(get_worksheet_func))
        if not text:
            await update.message.reply_text(random.choice(TIRE_FACTS), parse_mode="Markdown")
            return
        await update.message.reply_text(text, parse_mode="Markdown", reply_markup=markup)

    async def quiz_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
        query = update.callback_query
        await query.answer("✅ Перевірено!")

    app.add_handler(CommandHandler("game", game_command))
    app.add_handler(CallbackQueryHandler(quiz_callback, pattern="^qz_"))
