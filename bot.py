import io
import json
import os
import re
import threading
import urllib.parse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import gspread
import openai
import pandas as pd
from openpyxl import Workbook
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from pause_module import register_pause_handlers

# ----------------- НАЛАШТУВАННЯ -----------------
TELEGRAM_BOT_TOKEN = os.environ.get(
    "TELEGRAM_BOT_TOKEN", "8767386740:AAG_vZSBP-duKwFR_YYgSN-Yr7ia39rSw6c"
)
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "ТВІЙ_OPENAI_API_KEY")
openai.api_key = OPENAI_API_KEY

SPREADSHEET_NAME = os.environ.get("SPREADSHEET_NAME", "шини 2026")
APP_BASE_URL = os.environ.get("APP_BASE_URL", "https://tire-bot-lggb.onrender.com").rstrip("/")
PALLET_MAX = 16
_OPT_LAST_SNAPSHOT = None
_GS_LOCK = threading.Lock()

PHOTO_EXTS = (".jpeg", ".jpg", ".png", ".webp", ".avif")

DEPT_SHEETS = {
    "tires": None,  # sheet1
    "plumbing": "Сантехніка",
}


def _normalize_dept(dept: str) -> str:
    d = str(dept or "").strip().lower()
    if d in ("plumbing", "sant", "san", "сантехніка", "сантехника"):
        return "plumbing"
    return "tires"


def get_gspread_client():
    """Підключення до Google API через змінну середовища або файл credentials.json."""
    creds_env = os.environ.get("GOOGLE_CREDENTIALS", "").strip()
    if creds_env:
        creds_dict = json.loads(creds_env)
        return gspread.service_account_from_dict(creds_dict)
    return gspread.service_account(filename="credentials.json")


def get_spreadsheet():
    gc = get_gspread_client()
    return gc.open(SPREADSHEET_NAME)


def get_worksheet_for_dept(dept: str = "tires"):
    norm = _normalize_dept(dept)
    spreadsheet = get_spreadsheet()
    if norm == "plumbing":
        return spreadsheet.worksheet("Сантехніка")
    return spreadsheet.sheet1


def get_worksheet():
    """Перший аркуш таблиці («Шини»)."""
    return get_spreadsheet().sheet1


def _clean_code(val) -> str:
    s = str(val or "").strip()
    if s.endswith(".0"):
        s = s[:-2]
    return s.strip()


def _parse_int(val, default=0) -> int:
    s = str(val or "").strip().replace(" ", "").replace(",", ".")
    if not s:
        return default
    try:
        return int(float(s))
    except Exception:
        return default


def _worker_from_headers(headers) -> str:
    raw = headers.get("X-Worker-Name", "")
    if raw:
        try:
            decoded = urllib.parse.unquote(raw).strip()
            if decoded:
                return decoded
        except Exception:
            pass
    return "WebApp"


# ----------------- ПОШУК ФОТО (АРТИКУЛ -> НАЗВА) -----------------
def resolve_photo_file(code: str = "", name: str = "", dept: str = "tires"):
    base_dir = os.path.dirname(os.path.abspath(__file__))
    norm_dept = _normalize_dept(dept)
    dirs = []
    if norm_dept == "plumbing":
        dirs.append(os.path.join(base_dir, "photo", "plumbing"))
    dirs.append(os.path.join(base_dir, "photo"))

    clean_c = re.sub(r"[^A-Za-z0-9_-]", "", _clean_code(code)).lower()
    if clean_c:
        for d in dirs:
            if not os.path.isdir(d):
                continue
            for ext in PHOTO_EXTS:
                cand = os.path.join(d, clean_c + ext)
                if os.path.isfile(cand):
                    return cand
            for fn in os.listdir(d):
                stem, ext = os.path.splitext(fn)
                if ext.lower() in PHOTO_EXTS and stem.lower() == clean_c:
                    return os.path.join(d, fn)

    name_low = str(name or "").lower()
    if name_low:
        for d in dirs:
            if not os.path.isdir(d):
                continue
            for fn in os.listdir(d):
                stem, ext = os.path.splitext(fn)
                if ext.lower() in PHOTO_EXTS and len(stem) >= 3 and stem.lower() in name_low:
                    return os.path.join(d, fn)
    return None


def get_tire_photo(name, code: str = "", dept: str = "tires"):
    return resolve_photo_file(code=code, name=name, dept=dept)


# ----------------- ФУНКЦІЯ ЛОГУВАННЯ У ЖУРНАЛ -----------------
def log_to_history(user_or_name, code, action, old_qty, new_qty, dept: str = "tires"):
    try:
        with _GS_LOCK:
            spreadsheet = get_spreadsheet()
            try:
                history_sheet = spreadsheet.worksheet("Історія")
            except Exception:
                return

            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if hasattr(user_or_name, "id"):
                username = (
                    f"@{user_or_name.username}"
                    if getattr(user_or_name, "username", None)
                    else f"{user_or_name.first_name} (ID: {user_or_name.id})"
                )
            else:
                username = str(user_or_name or "WebApp")

            if action == "inc":
                action_text = "Додано (+1)"
            elif action == "dec":
                action_text = "Зменшено (-1)"
            elif action == "add_new":
                action_text = "Створено новий рядок"
            elif action == "set":
                action_text = "Встановлено точну кількість"
            else:
                action_text = str(action)

            dept_label = "Сантехніка" if _normalize_dept(dept) == "plumbing" else "Шини"
            history_sheet.append_row(
                [now, username, _clean_code(code), f"[{dept_label}] {action_text}", old_qty, new_qty]
            )
    except Exception as e:
        print(f"⚠️ Помилка запису в історію: {e}")


# ----------------- ЗАВАНТАЖЕННЯ ДАНИХ ДЛЯ ВЕБ-ІНТЕРФЕЙСУ -----------------
def load_full_state(dept: str = "tires"):
    norm_dept = _normalize_dept(dept)
    spreadsheet = get_spreadsheet()
    sheet = get_worksheet_for_dept(norm_dept)
    all_values = sheet.get_all_values()
    rows = all_values[3:] if len(all_values) > 3 else []

    items = []
    catalog = {}
    for idx, r in enumerate(rows):
        pallet = str(r[0]).strip() if len(r) > 0 else ""
        code = _clean_code(r[1]) if len(r) > 1 else ""
        size = str(r[2]).strip() if len(r) > 2 else ""
        name = str(r[3]).strip() if len(r) > 3 else ""
        qty = _parse_int(r[4], 0) if len(r) > 4 else 0

        if not code and not name:
            continue

        item = {
            "id": idx + 1,
            "row": idx + 4,
            "pallet": pallet,
            "code": code,
            "size": size,
            "name": name,
            "qty": qty,
        }
        items.append(item)
        if code and code not in catalog:
            catalog[code] = {"size": size, "name": name, "src": "таблиці"}

    history = []
    try:
        hist_ws = spreadsheet.worksheet("Історія")
        h_vals = hist_ws.get_all_values()
        for hr in reversed(h_vals[1:]):
            if not hr:
                continue
            t_str = str(hr[0]).strip() if len(hr) > 0 else ""
            u_str = str(hr[1]).strip() if len(hr) > 1 else ""
            c_str = _clean_code(hr[2]) if len(hr) > 2 else ""
            a_str = str(hr[3]).strip() if len(hr) > 3 else ""
            was_v = _parse_int(hr[4], 0) if len(hr) > 4 else 0
            bec_v = _parse_int(hr[5], 0) if len(hr) > 5 else 0
            meta = catalog.get(c_str, {})
            history.append(
                {
                    "time": t_str[:16],
                    "user": u_str,
                    "code": c_str,
                    "action": a_str,
                    "was": was_v,
                    "became": bec_v,
                    "diff": bec_v - was_v,
                    "loc": "",
                    "name": meta.get("name", ""),
                    "size": meta.get("size", ""),
                }
            )
    except Exception:
        pass

    sklad = []
    sklad_sheet_name = "Склад Сантехніка" if norm_dept == "plumbing" else "Склад"
    try:
        sk_ws = spreadsheet.worksheet(sklad_sheet_name)
        s_vals = sk_ws.get_all_values()
        for sr in s_vals[1:]:
            c_str = _clean_code(sr[0]) if len(sr) > 0 else ""
            n_str = str(sr[1]).strip() if len(sr) > 1 else ""
            q_v = _parse_int(sr[2], 0) if len(sr) > 2 else 0
            if c_str or n_str:
                sklad.append({"code": c_str, "name": n_str, "qty": q_v})
                if c_str and c_str not in catalog:
                    catalog[c_str] = {"size": "", "name": n_str, "src": "складу"}
    except Exception:
        pass

    return {"items": items, "history": history[:120], "sklad": sklad, "catalog": catalog, "dept": norm_dept}


def _rewrite_main_sheet_from_items(items_list, dept: str = "tires"):
    with _GS_LOCK:
        sheet = get_worksheet_for_dept(dept)
        existing = sheet.get_all_values()
        max_rows = max(len(existing), 4)
        if max_rows > 3:
            sheet.batch_clear([f"A4:E{max_rows}"])
        out_rows = [
            [
                str(it.get("pallet", "")).strip(),
                _clean_code(it.get("code", "")),
                str(it.get("size", "")).strip(),
                str(it.get("name", "")).strip(),
                int(_parse_int(it.get("qty", 0), 0)),
            ]
            for it in items_list
        ]
        if out_rows:
            sheet.update(f"A4:E{3 + len(out_rows)}", out_rows, value_input_option="USER_ENTERED")


# ----------------- ПОШУК -----------------
def search_tires(query: str, dept: str = "tires"):
    try:
        sheet = get_worksheet_for_dept(dept)
        data = sheet.get_all_values()
        rows = data[3:]
        df = pd.DataFrame(rows, columns=["pallet", "code", "size", "name", "qty"])
        df = df.dropna(subset=["code"])
        df["code"] = df["code"].astype(str).str.split(".").str[0].str.strip()
    except Exception as e:
        return f"⚠️ Помилка завантаження даних з Google Таблиці: {e}"

    query_clean = str(query).strip().lower()
    results = []
    for idx, row in df.iterrows():
        if query_clean in f"{row['code']} {row['size']} {row['name']}".lower():
            results.append(
                {
                    "row_index": idx + 4,
                    "pallet": row["pallet"],
                    "code": row["code"],
                    "size": row["size"],
                    "name": row["name"],
                    "qty": row["qty"],
                }
            )
    return results


def add_tire_to_sheet(pallet: str, code: str, qty: int, size_override: str = "", name_override: str = "", dept: str = "tires"):
    try:
        with _GS_LOCK:
            sheet = get_worksheet_for_dept(dept)
            data = sheet.get_all_values()
            rows = data[3:]
            df = pd.DataFrame(rows, columns=["pallet", "code", "size", "name", "qty"])
            df["code_clean"] = df["code"].astype(str).str.split(".").str[0].str.strip()

            target_code = _clean_code(code)
            matched_rows = df[df["code_clean"] == target_code]
            if matched_rows.empty and len(target_code) >= 4:
                matched_rows = df[df["code_clean"].str.contains(target_code, na=False)]

            if not matched_rows.empty:
                found_item = matched_rows.iloc[0]
                size = str(found_item["size"]).strip() or size_override.strip()
                name = str(found_item["name"]).strip() or name_override.strip()
            else:
                size = size_override.strip()
                name = name_override.strip()
                if not name and _normalize_dept(dept) != "plumbing":
                    return None, f"❌ Артикул `{code}` не знайдено у таблиці. Вкажіть назву або додайте через форму."

            new_row = [str(pallet).strip(), str(target_code), str(size), str(name), int(qty)]
            sheet.append_row(new_row, value_input_option="USER_ENTERED")
            return {"pallet": str(pallet).strip(), "code": target_code, "size": size, "name": name, "qty": int(qty)}, None
    except Exception as e:
        return None, f"⚠️ Помилка виконання запису у Google Таблицю: {e}"


# ----------------- EXCEL ЗВІТИ -----------------
def build_xlsx_bytes(kind: str, mode: str = "min", dept: str = "tires") -> bytes:
    norm_dept = _normalize_dept(dept)
    st = load_full_state(dept=norm_dept)
    items = st["items"]
    wb = Workbook()
    ws = wb.active

    if "zvirka" in str(kind).lower():
        ws.title = "Звірка склад"
        sklad_col = "Аркуш Склад Сантехніка" if norm_dept == "plumbing" else "Аркуш Склад"
        our_col = "Таблиця Сантехніка" if norm_dept == "plumbing" else "Таблиця шин"
        ws.append(["Артикул", "Назва", our_col, sklad_col, "Різниця"])
        our_map = {}
        name_map = {}
        for it in items:
            c = it["code"]
            if c:
                our_map[c] = our_map.get(c, 0) + _parse_int(it["qty"], 0)
                if it["name"] and c not in name_map:
                    name_map[c] = it["name"]
        seen = set()
        for sk in st["sklad"]:
            c = sk["code"]
            seen.add(c)
            ours = our_map.get(c, 0)
            sk_q = _parse_int(sk["qty"], 0)
            if ours != sk_q:
                ws.append([c, sk["name"] or name_map.get(c, ""), ours, sk_q, ours - sk_q])
        for c, ours in our_map.items():
            if c not in seen and ours != 0:
                ws.append([c, name_map.get(c, ""), ours, 0, ours])
    else:
        ws.title = "Залишки"
        ws.append(["№ палети / Локація", "Код товару", "Розмір", "Назва", "Кількість"])
        for it in items:
            ws.append([it["pallet"], it["code"], it["size"], it["name"], it["qty"]])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ----------------- ВЕБ-СЕРВЕР -----------------
class TireAppHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Telegram-Init-Data, X-Worker-Name")
        self.send_header("Access-Control-Expose-Headers", "Content-Disposition")

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def _send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, data: bytes, content_type: str, filename: str = None, status=200):
        self.send_response(status)
        self._send_cors_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length", 0))
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        return json.loads(raw) if raw.strip() else {}

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path in ("/health", "/healthz"):
            self._send_bytes(b"OK", "text/plain; charset=utf-8")
            return

        if path in ("/", "/index.html"):
            html_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
            if os.path.exists(html_path):
                with open(html_path, "rb") as f:
                    self._send_bytes(f.read(), "text/html; charset=utf-8")
            else:
                self._send_bytes(b"<h1>index.html not found</h1>", "text/html; charset=utf-8", status=404)
            return

        if path.startswith("/photo/"):
            rel = urllib.parse.unquote(path[len("/photo/") :])
            dept = qs.get("dept", ["tires"])[0]
            stem, ext = os.path.splitext(os.path.basename(rel))
            if ext.lower() in PHOTO_EXTS:
                found = resolve_photo_file(code=stem, name=stem, dept=dept)
            else:
                found = resolve_photo_file(code=rel, name=rel, dept=dept)
            if found and os.path.isfile(found):
                ext_f = os.path.splitext(found)[1].lower()
                mime = {
                    ".jpg": "image/jpeg",
                    ".jpeg": "image/jpeg",
                    ".png": "image/png",
                    ".webp": "image/webp",
                    ".avif": "image/avif",
                }.get(ext_f, "application/octet-stream")
                with open(found, "rb") as f:
                    self._send_bytes(f.read(), mime)
            else:
                self.send_response(404)
                self.end_headers()
            return

        if path == "/api/tires":
            try:
                dept = qs.get("dept", ["tires"])[0]
                self._send_json(load_full_state(dept=dept))
            except Exception as e:
                self._send_json({"error": str(e)}, status=500)
            return

        if path.startswith("/api/export/"):
            mode = qs.get("mode", ["min"])[0]
            dept = qs.get("dept", ["tires"])[0]
            xlsx_mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            try:
                raw_xlsx = build_xlsx_bytes(path, mode=mode, dept=dept)
                self._send_bytes(raw_xlsx, xlsx_mime, filename=f"{dept}_export.xlsx")
            except Exception as e:
                self._send_json({"error": str(e)}, status=500)
            return

        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        global _OPT_LAST_SNAPSHOT
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        worker = _worker_from_headers(self.headers)
        try:
            body = self._read_json_body()
        except Exception as e:
            self._send_json({"error": f"Invalid JSON: {e}"}, status=400)
            return

        try:
            dept = _normalize_dept(body.get("dept", "tires"))

            if path == "/api/qty":
                row = _parse_int(body.get("row"), 0)
                code = _clean_code(body.get("code", ""))
                new_qty = max(0, _parse_int(body.get("new_qty"), 0))
                with _GS_LOCK:
                    sheet = get_worksheet_for_dept(dept)
                    old_qty = _parse_int(sheet.cell(row, 5).value, 0) if row >= 4 else 0
                    if row >= 4:
                        sheet.update_cell(row, 5, new_qty)
                log_to_history(worker, code, "set", old_qty, new_qty, dept=dept)
                self._send_json({"ok": True, "new_qty": new_qty})
                return

            if path == "/api/add":
                pallet = str(body.get("pallet", "")).strip()
                code = _clean_code(body.get("code", ""))
                size = str(body.get("size", "")).strip()
                name = str(body.get("name", "")).strip()
                qty = max(0, _parse_int(body.get("qty"), 0))
                res_item, err = add_tire_to_sheet(pallet, code, qty, size_override=size, name_override=name, dept=dept)
                if err:
                    self._send_json({"error": err}, status=400)
                    return
                log_to_history(worker, res_item["code"], "add_new", 0, qty, dept=dept)
                self._send_json({"ok": True, "item": res_item})
                return

            if path == "/api/move":
                from_row = _parse_int(body.get("from_row"), 0)
                code = _clean_code(body.get("code", ""))
                size = str(body.get("size", "")).strip()
                name = str(body.get("name", "")).strip()
                to_pallet = str(body.get("to_pallet", "")).strip()
                qty = max(1, _parse_int(body.get("qty"), 1))
                with _GS_LOCK:
                    sheet = get_worksheet_for_dept(dept)
                    old_qty = _parse_int(sheet.cell(from_row, 5).value, 0) if from_row >= 4 else qty
                    rem_qty = max(0, old_qty - qty)
                    if from_row >= 4:
                        sheet.update_cell(from_row, 5, rem_qty)
                    sheet.append_row([to_pallet, code, size, name, qty], value_input_option="USER_ENTERED")
                log_to_history(worker, code, "Переміщено", old_qty, rem_qty, dept=dept)
                self._send_json({"ok": True})
                return

            if path == "/api/movepallet":
                from_loc = str(body.get("from_loc", "")).strip()
                to_loc = str(body.get("to_loc", "")).strip()
                st = load_full_state(dept=dept)
                moved = 0
                for it in st["items"]:
                    if str(it["pallet"]).strip() == from_loc:
                        it["pallet"] = to_loc
                        moved += 1
                _rewrite_main_sheet_from_items(st["items"], dept=dept)
                log_to_history(worker, "—", "Перенесено палету", moved, moved, dept=dept)
                self._send_json({"ok": True, "moved": moved})
                return

            if path == "/api/cleanup":
                st = load_full_state(dept=dept)
                before = len(st["items"])
                kept = [it for it in st["items"] if _parse_int(it["qty"], 0) > 0]
                _rewrite_main_sheet_from_items(kept, dept=dept)
                log_to_history(worker, "—", "Очищення 0 шт.", before, len(kept), dept=dept)
                self._send_json({"ok": True, "removed": before - len(kept)})
                return

            if path == "/api/optimize/apply":
                mode = body.get("mode", "min")
                st = load_full_state(dept="tires")
                _OPT_LAST_SNAPSHOT = st["items"]
                sim = {str(i): {} for i in range(1, 45)}
                non_num = []
                for it in st["items"]:
                    p = str(it["pallet"]).strip()
                    q = max(0, _parse_int(it["qty"], 0))
                    if re.fullmatch(r"\d+", p) and 1 <= int(p) <= 44 and q > 0:
                        c = it["code"]
                        sim[p].setdefault(c, {"qty": 0, "size": it["size"], "name": it["name"]})["qty"] += q
                    else:
                        non_num.append(it)
                tot_of = lambda pk: sum(v["qty"] for v in sim[pk].values())
                for i in range(1, 45):
                    p = str(i)
                    while tot_of(p) > PALLET_MAX:
                        codes = list(sim[p].keys())
                        if not codes:
                            break
                        c = codes[-1]
                        target = next((str(j) for j in range(1, 45) if str(j) != p and tot_of(str(j)) < PALLET_MAX), None)
                        if not target:
                            break
                        take = min(sim[p][c]["qty"], tot_of(p) - PALLET_MAX, PALLET_MAX - tot_of(target))
                        sim[p][c]["qty"] -= take
                        sim[target].setdefault(c, {"qty": 0, "size": sim[p][c]["size"], "name": sim[p][c]["name"]})["qty"] += take
                        if sim[p][c]["qty"] <= 0:
                            del sim[p][c]
                rebuilt = []
                for i in range(1, 45):
                    p = str(i)
                    for c, info in sim[p].items():
                        if info["qty"] > 0:
                            rebuilt.append({"pallet": p, "code": c, "size": info["size"], "name": info["name"], "qty": info["qty"]})
                rebuilt.extend(non_num)
                _rewrite_main_sheet_from_items(rebuilt, dept="tires")
                log_to_history(worker, "—", "Оптимізація", len(st["items"]), len(rebuilt), dept="tires")
                self._send_json({"ok": True})
                return

            if path == "/api/optimize/undo":
                if _OPT_LAST_SNAPSHOT is not None:
                    _rewrite_main_sheet_from_items(_OPT_LAST_SNAPSHOT, dept="tires")
                    _OPT_LAST_SNAPSHOT = None
                self._send_json({"ok": True})
                return

            self.send_response(404)
            self.end_headers()
        except Exception as e:
            self._send_json({"error": str(e)}, status=500)


def run_web_server():
    port = int(os.environ.get("PORT", 8080))
    server = ThreadingHTTPServer(("0.0.0.0", port), TireAppHandler)
    print(f"🌐 Веб-сервер Mini App запущений на порту {port}")
    server.serve_forever()


threading.Thread(target=run_web_server, daemon=True).start()


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    print(f"⚠️ Сталася помилка при обробці оновлення: {context.error}")


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        sheet = get_worksheet()
        data = sheet.get_all_values()
        rows = data[3:]
        df = pd.DataFrame(rows, columns=["pallet", "code", "size", "name", "qty"])
        df = df.dropna(subset=["code"])
        df["qty"] = pd.to_numeric(df["qty"], errors="coerce").fillna(0)
        total_qty = int(df["qty"].sum())
        await update.message.reply_text(f"📊 Загалом на складі шин: **{total_qty} шт.** ({len(df)} позицій)", parse_mode="Markdown")
    except Exception as e:
        await update.message.reply_text(f"⚠️ Помилка: {e}")


async def add_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw_args = " ".join(context.args).strip() if context.args else ""
    tokens = [t.strip() for t in re.split(r"[\s,]+", raw_args) if t.strip()]
    if len(tokens) < 3 or not tokens[2].isdigit():
        await update.message.reply_text("Формат: `/add [палета] [артикул] [кількість]`", parse_mode="Markdown")
        return
    item_data, err = add_tire_to_sheet(tokens[0], tokens[1], int(tokens[2]), dept="tires")
    if err:
        await update.message.reply_text(err, parse_mode="Markdown")
        return
    log_to_history(update.effective_user, item_data["code"], "add_new", 0, item_data["qty"], dept="tires")
    await update.message.reply_text(f"✅ Додано: `{item_data['code']}` ({item_data['qty']} шт.) на `{item_data['pallet']}`", parse_mode="Markdown")


async def sant_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query_text = " ".join(context.args).strip() if context.args else ""
    if not query_text:
        await update.message.reply_text(
            f"🚿 **Сантехніка** — пошук за артикулом або назвою.\n"
            f"Приклад: `/sant 40712345`\n"
            f"Посилання на відділ: {APP_BASE_URL}/?dept=plumbing",
            parse_mode="Markdown",
        )
        return
    results = search_tires(query_text, dept="plumbing")
    if isinstance(results, str):
        await update.message.reply_text(results)
        return
    if not results:
        await update.message.reply_text(f"❌ У «Сантехніка» нічого не знайдено за «{query_text}».")
        return
    first = results[0]
    photo_path = get_tire_photo(first["name"], code=first["code"], dept="plumbing")
    if photo_path and os.path.isfile(photo_path):
        with open(photo_path, "rb") as pf:
            await update.message.reply_photo(photo=pf, caption=f"🚿 {first['code']} — {first['name']}")
    for it in results[:15]:
        await update.message.reply_text(
            f"🚿 Локація: **{it['pallet'] or '—'}**\n• Артикул: `{it['code']}`\n• Назва: {it['name']}\n• Кількість: **{it['qty']} шт.**",
            parse_mode="Markdown",
        )


async def send_search_results(update: Update, results, dept: str = "tires"):
    if not results:
        return
    first = results[0]
    photo_path = get_tire_photo(first["name"], code=first["code"], dept=dept)
    if photo_path and os.path.isfile(photo_path):
        with open(photo_path, "rb") as pf:
            await update.message.reply_photo(photo=pf, caption=f"📷 {first['name']}")
    for item in results:
        text = (
            f"📍 Локація / Палета: {item['pallet']}\n"
            f"• Артикул: {item['code']}\n"
            f"• Розмір: {item['size']}\n"
            f"• Назва: {item['name']}\n"
            f"• Кількість: {item['qty']} шт."
        )
        keyboard = [[
            InlineKeyboardButton("➖ 1", callback_data=f"dec_{item['row_index']}"),
            InlineKeyboardButton(f"К-сть: {item['qty']}", callback_data=f"set_{item['row_index']}"),
            InlineKeyboardButton("➕ 1", callback_data=f"inc_{item['row_index']}"),
        ]]
        await update.message.reply_text(text=text, reply_markup=InlineKeyboardMarkup(keyboard))


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    kb = [[
        InlineKeyboardButton("🛞 Автошини", url=f"{APP_BASE_URL}/?dept=tires"),
        InlineKeyboardButton("🚿 Сантехніка", url=f"{APP_BASE_URL}/?dept=plumbing"),
    ]]
    await update.message.reply_text(
        "👋 Привіт! Обирай відділ або надсилай артикул для пошуку:\n"
        "• `/sant [артикул]` — пошук у «Сантехніка»\n"
        "• `/game` — вікторина та пауза",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(kb),
    )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_data = context.user_data
    text_input = update.message.text.strip()
    if "waiting_for_row" in user_data:
        row_index = user_data.pop("waiting_for_row")
        if not text_input.isdigit():
            await update.message.reply_text("⚠️ Введіть число:")
            user_data["waiting_for_row"] = row_index
            return
        new_qty = int(text_input)
        with _GS_LOCK:
            sheet = get_worksheet()
            old_qty = _parse_int(sheet.cell(row_index, 5).value, 0)
            sheet.update_cell(row_index, 5, new_qty)
            code = sheet.cell(row_index, 2).value
        log_to_history(update.effective_user, code, "set", old_qty, new_qty, dept="tires")
        await update.message.reply_text(f"✅ Оновлено: `{code}` → **{new_qty} шт.**", parse_mode="Markdown")
        return

    results = search_tires(text_input, dept="tires")
    if isinstance(results, str):
        await update.message.reply_text(results)
        return
    if not results:
        await update.message.reply_text(f"❌ За запитом «{text_input}» нічого не знайдено.")
        return
    await send_search_results(update, results, dept="tires")


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    parts = (query.data or "").split("_")
    if len(parts) != 2:
        return
    action, row_str = parts
    row_index = int(row_str)
    if action == "set":
        context.user_data["waiting_for_row"] = row_index
        await query.message.reply_text("⌨️ Введіть нову точну кількість:")
        return
    with _GS_LOCK:
        sheet = get_worksheet()
        old_qty = _parse_int(sheet.cell(row_index, 5).value, 0)
        new_qty = old_qty + 1 if action == "inc" else max(0, old_qty - 1)
        sheet.update_cell(row_index, 5, new_qty)
        code = sheet.cell(row_index, 2).value
    log_to_history(query.from_user, code, action, old_qty, new_qty, dept="tires")
    kb = [[
        InlineKeyboardButton("➖ 1", callback_data=f"dec_{row_index}"),
        InlineKeyboardButton(f"К-сть: {new_qty}", callback_data=f"set_{row_index}"),
        InlineKeyboardButton("➕ 1", callback_data=f"inc_{row_index}"),
    ]]
    try:
        await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(kb))
    except Exception:
        pass


if __name__ == "__main__":
    app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(CommandHandler("add", add_command))
    app.add_handler(CommandHandler("sant", sant_command))
    register_pause_handlers(app, get_worksheet)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_error_handler(error_handler)
    print("🤖 Бот запущений!")
    app.run_polling()
