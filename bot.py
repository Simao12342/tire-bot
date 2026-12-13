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
PALLET_MAX = 16
_OPT_LAST_SNAPSHOT = None
_GS_LOCK = threading.Lock()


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


# ----------------- ФУНКЦІЯ ЛОГУВАННЯ У ЖУРНАЛ -----------------
def log_to_history(user_or_name, code, action, old_qty, new_qty, loc="", name="", size=""):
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

            history_sheet.append_row(
                [now, username, _clean_code(code), action_text, old_qty, new_qty]
            )
    except Exception as e:
        print(f"⚠️ Помилка запису в історію: {e}")


# ----------------- ЗАВАНТАЖЕННЯ ДАНИХ ДЛЯ ВЕБ-ІНТЕРФЕЙСУ -----------------
def load_full_state():
    spreadsheet = get_spreadsheet()
    sheet = spreadsheet.sheet1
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
    try:
        sk_ws = spreadsheet.worksheet("Склад")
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

    return {"items": items, "history": history[:120], "sklad": sklad, "catalog": catalog}


def _rewrite_main_sheet_from_items(items_list):
    """Повністю перезаписує таблицю позицій (з 4-го рядка) списком словників."""
    with _GS_LOCK:
        sheet = get_worksheet()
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


# ----------------- ФУНКЦІЯ ПОШУКУ -----------------
def search_tires(query: str):
    try:
        sheet = get_worksheet()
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
        code_str = str(row["code"]).lower()
        size_str = str(row["size"]).lower()
        name_str = str(row["name"]).lower()

        if query_clean in code_str or query_clean in size_str or query_clean in name_str:
            sheet_row_index = idx + 4
            results.append(
                {
                    "row_index": sheet_row_index,
                    "pallet": row["pallet"],
                    "code": row["code"],
                    "size": row["size"],
                    "name": row["name"],
                    "qty": row["qty"],
                }
            )

    if not results:
        digits_only = re.sub(r"\D", "", query_clean)
        if len(digits_only) >= 4:
            for idx, row in df.iterrows():
                if digits_only in str(row["code"]):
                    sheet_row_index = idx + 4
                    results.append(
                        {
                            "row_index": sheet_row_index,
                            "pallet": row["pallet"],
                            "code": row["code"],
                            "size": row["size"],
                            "name": row["name"],
                            "qty": row["qty"],
                        }
                    )

    return results


# ----------------- ФУНКЦІЯ ДОДАВАННЯ ТОВАРУ -----------------
def add_tire_to_sheet(pallet: str, code: str, qty: int, size_override: str = "", name_override: str = ""):
    try:
        with _GS_LOCK:
            sheet = get_worksheet()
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
                if not name:
                    return (
                        None,
                        f"❌ Артикул `{code}` не знайдено у таблиці. Вкажіть назву або додайте через форму.",
                    )

            new_row = [str(pallet).strip(), str(target_code), str(size), str(name), int(qty)]
            sheet.append_row(new_row, value_input_option="USER_ENTERED")

            return {
                "pallet": str(pallet).strip(),
                "code": target_code,
                "size": size,
                "name": name,
                "qty": int(qty),
            }, None
    except Exception as e:
        return None, f"⚠️ Помилка виконання запису у Google Таблицю: {e}"


# ----------------- ГЕНЕРАЦІЯ EXCEL ЗВІТІВ -----------------
def build_xlsx_bytes(kind: str, mode: str = "min") -> bytes:
    st = load_full_state()
    items = st["items"]
    wb = Workbook()
    ws = wb.active

    if kind == "table":
        ws.title = "Залишки"
        ws.append(["№ палети", "Код товару", "Розмір", "Тип (модель) резини", "Кількість"])
        for it in items:
            ws.append([it["pallet"], it["code"], it["size"], it["name"], it["qty"]])
    elif kind == "zvirka":
        ws.title = "Звірка склад"
        ws.append(["Код товару", "Назва", "Таблиця шин", "Аркуш Склад", "Різниця"])
        our_map = {}
        for it in items:
            if it["code"]:
                our_map[it["code"]] = our_map.get(it["code"], 0) + _parse_int(it["qty"], 0)
        for sk in st["sklad"]:
            ours = our_map.get(sk["code"], 0)
            sk_q = _parse_int(sk["qty"], 0)
            ws.append([sk["code"], sk["name"], ours, sk_q, ours - sk_q])
    elif kind == "sales":
        ws.title = "Списання"
        ws.append(["Дата/час", "Користувач", "Код товару", "Дія", "Було", "Стало", "Зміна"])
        for h in st["history"]:
            if h.get("diff", 0) < 0:
                ws.append([h["time"], h["user"], h["code"], h["action"], h["was"], h["became"], h["diff"]])
    elif kind == "zal":
        ws.title = "Вітрина зал"
        ws.append(["Код товару", "Назва", "Всього на складі", "Локації"])
        zal_codes = {
            it["code"]
            for it in items
            if str(it["pallet"]).strip().lower() == "вітрина зал" and it["qty"] > 0
        }
        grouped = {}
        for it in items:
            if it["qty"] > 0 and it["code"] not in zal_codes:
                g = grouped.setdefault(
                    it["code"], {"code": it["code"], "name": it["name"], "total": 0, "locs": []}
                )
                g["total"] += it["qty"]
                g["locs"].append(f"{it['pallet']} ({it['qty']})")
        for g in sorted(grouped.values(), key=lambda x: -x["total"]):
            ws.append([g["code"], g["name"], g["total"], ", ".join(g["locs"])])
    else:
        ws.title = "Дашборд"
        ws.append(["№ палети", "Код товару", "Розмір", "Тип (модель) резини", "Кількість"])
        for it in items:
            ws.append([it["pallet"], it["code"], it["size"], it["name"], it["qty"]])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ----------------- ВЕБ-СЕРВЕР (MINI APP + API + HEALTHCHECK) -----------------
class TireAppHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def _send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, data: bytes, content_type: str, filename: str = None, status=200):
        self.send_response(status)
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
            fname = urllib.parse.unquote(path[len("/photo/") :])
            safe_name = os.path.basename(fname)
            photo_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "photo", safe_name)
            if os.path.isfile(photo_path):
                ext = os.path.splitext(safe_name)[1].lower()
                mime = {
                    ".jpg": "image/jpeg",
                    ".jpeg": "image/jpeg",
                    ".png": "image/png",
                    ".webp": "image/webp",
                    ".avif": "image/avif",
                }.get(ext, "application/octet-stream")
                with open(photo_path, "rb") as f:
                    self._send_bytes(f.read(), mime)
            else:
                self.send_response(404)
                self.end_headers()
            return

        if path == "/api/tires":
            try:
                data = load_full_state()
                self._send_json(data)
            except Exception as e:
                self._send_json({"error": str(e)}, status=500)
            return

        if path.startswith("/api/export/"):
            mode = qs.get("mode", ["min"])[0]
            xlsx_mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            mapping = {
                "/api/export/dashboard.xlsx": ("dashboard", "dashboard.xlsx"),
                "/api/export/table.xlsx": ("table", "tires_table.xlsx"),
                "/api/export/zvirka.xlsx": ("zvirka", "zvirka_sklad.xlsx"),
                "/api/export/sales.xlsx": ("sales", "zvirka_prodazhiv.xlsx"),
                "/api/export/zal.xlsx": ("zal", "vitrina_zal.xlsx"),
                "/api/export/optimize.xlsx": ("optimize", f"optimize_{mode}.xlsx"),
            }
            if path in mapping:
                kind, fname = mapping[path]
                try:
                    raw_xlsx = build_xlsx_bytes(kind, mode=mode)
                    self._send_bytes(raw_xlsx, xlsx_mime, filename=fname)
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
            if path == "/api/qty":
                row = _parse_int(body.get("row"), 0)
                code = _clean_code(body.get("code", ""))
                new_qty = max(0, _parse_int(body.get("new_qty"), 0))
                with _GS_LOCK:
                    sheet = get_worksheet()
                    old_qty = _parse_int(sheet.cell(row, 5).value, 0) if row >= 4 else 0
                    if row >= 4:
                        sheet.update_cell(row, 5, new_qty)
                log_to_history(worker, code, "set", old_qty, new_qty)
                self._send_json({"ok": True, "new_qty": new_qty})
                return

            if path == "/api/add":
                pallet = str(body.get("pallet", "")).strip()
                code = _clean_code(body.get("code", ""))
                size = str(body.get("size", "")).strip()
                name = str(body.get("name", "")).strip()
                qty = max(0, _parse_int(body.get("qty"), 0))
                res_item, err = add_tire_to_sheet(pallet, code, qty, size_override=size, name_override=name)
                if err:
                    self._send_json({"error": err}, status=400)
                    return
                log_to_history(worker, res_item["code"], "add_new", 0, qty)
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
                    sheet = get_worksheet()
                    old_qty = _parse_int(sheet.cell(from_row, 5).value, 0) if from_row >= 4 else qty
                    rem_qty = max(0, old_qty - qty)
                    if from_row >= 4:
                        sheet.update_cell(from_row, 5, rem_qty)
                    sheet.append_row([to_pallet, code, size, name, qty], value_input_option="USER_ENTERED")
                log_to_history(worker, code, "Переміщено", old_qty, rem_qty)
                self._send_json({"ok": True})
                return

            if path == "/api/movepallet":
                from_loc = str(body.get("from_loc", "")).strip()
                to_loc = str(body.get("to_loc", "")).strip()
                st = load_full_state()
                moved = 0
                for it in st["items"]:
                    if str(it["pallet"]).strip() == from_loc:
                        it["pallet"] = to_loc
                        moved += 1
                _rewrite_main_sheet_from_items(st["items"])
                log_to_history(worker, "—", "Перенесено палету", moved, moved)
                self._send_json({"ok": True, "moved": moved})
                return

            if path == "/api/cleanup":
                st = load_full_state()
                before = len(st["items"])
                kept = [it for it in st["items"] if _parse_int(it["qty"], 0) > 0]
                _rewrite_main_sheet_from_items(kept)
                log_to_history(worker, "—", "Очищення 0 шт.", before, len(kept))
                self._send_json({"ok": True, "removed": before - len(kept)})
                return

            if path == "/api/optimize/apply":
                mode = body.get("mode", "min")
                st = load_full_state()
                _OPT_LAST_SNAPSHOT = st["items"]

                sim = {str(i): {} for i in range(1, 45)}
                non_num = []
                for it in st["items"]:
                    p = str(it["pallet"]).strip()
                    q = max(0, _parse_int(it["qty"], 0))
                    if re.fullmatch(r"\d+", p) and 1 <= int(p) <= 44:
                        if q > 0:
                            c = it["code"]
                            if c not in sim[p]:
                                sim[p][c] = {"qty": 0, "size": it["size"], "name": it["name"]}
                            sim[p][c]["qty"] += q
                    else:
                        non_num.append(it)

                def tot_of(p_key):
                    return sum(v["qty"] for v in sim[p_key].values())

                for i in range(1, 45):
                    p = str(i)
                    while tot_of(p) > PALLET_MAX:
                        codes = list(sim[p].keys())
                        if not codes:
                            break
                        c = codes[-1]
                        excess = min(sim[p][c]["qty"], tot_of(p) - PALLET_MAX)
                        target = None
                        for j in range(1, 45):
                            tp = str(j)
                            if tp != p and tot_of(tp) < PALLET_MAX:
                                target = tp
                                break
                        if not target:
                            break
                        take = min(excess, PALLET_MAX - tot_of(target))
                        sim[p][c]["qty"] -= take
                        if c not in sim[target]:
                            sim[target][c] = {
                                "qty": 0,
                                "size": sim[p][c]["size"],
                                "name": sim[p][c]["name"],
                            }
                        sim[target][c]["qty"] += take
                        if sim[p][c]["qty"] <= 0:
                            del sim[p][c]

                if mode == "min":
                    non_empty = sorted(
                        [str(i) for i in range(1, 45) if tot_of(str(i)) > 0],
                        key=lambda k: tot_of(k),
                    )
                    for src in non_empty:
                        need = tot_of(src)
                        if need <= 0:
                            continue
                        free_cap = sum(
                            PALLET_MAX - tot_of(str(j))
                            for j in range(1, 45)
                            if str(j) != src and 0 < tot_of(str(j)) < PALLET_MAX
                        )
                        if free_cap >= need:
                            for c in list(sim[src].keys()):
                                rem = sim[src][c]["qty"]
                                for j in range(1, 45):
                                    if rem <= 0:
                                        break
                                    dst = str(j)
                                    if dst == src or tot_of(dst) == 0 or tot_of(dst) >= PALLET_MAX:
                                        continue
                                    take = min(rem, PALLET_MAX - tot_of(dst))
                                    if take > 0:
                                        if c not in sim[dst]:
                                            sim[dst][c] = {
                                                "qty": 0,
                                                "size": sim[src][c]["size"],
                                                "name": sim[src][c]["name"],
                                            }
                                        sim[dst][c]["qty"] += take
                                        rem -= take
                                del sim[src][c]

                rebuilt = []
                for i in range(1, 45):
                    p = str(i)
                    for c, info in sim[p].items():
                        if info["qty"] > 0:
                            rebuilt.append(
                                {
                                    "pallet": p,
                                    "code": c,
                                    "size": info["size"],
                                    "name": info["name"],
                                    "qty": info["qty"],
                                }
                            )
                rebuilt.extend(non_num)
                _rewrite_main_sheet_from_items(rebuilt)
                log_to_history(worker, "—", "Оптимізація", len(st["items"]), len(rebuilt))
                self._send_json({"ok": True})
                return

            if path == "/api/optimize/undo":
                if _OPT_LAST_SNAPSHOT is not None:
                    _rewrite_main_sheet_from_items(_OPT_LAST_SNAPSHOT)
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


# ----------------- ГЛОБАЛЬНИЙ ОБРОБНИК ПОМИЛОК -----------------
async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    print(f"⚠️ Сталася помилка при обробці оновлення: {context.error}")


# ----------------- КОМАНДА СТАТИСТИКИ -----------------
async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        sheet = get_worksheet()
        data = sheet.get_all_values()
        rows = data[3:]

        df = pd.DataFrame(rows, columns=["pallet", "code", "size", "name", "qty"])
        df = df.dropna(subset=["code"])
        df["qty"] = pd.to_numeric(df["qty"], errors="coerce").fillna(0)

        total_positions = len(df)
        total_qty = int(df["qty"].sum())
        zero_qty = len(df[df["qty"] == 0])

        def get_season(name):
            n = str(name).lower()
            if any(w in n for w in ["зима", "зимовий", "winter", "шип", "ice", "snow"]):
                return "❄️ Зимові"
            elif any(w in n for w in ["літо", "літній", "summer"]):
                return "☀️ Літні"
            elif any(w in n for w in ["всесезон", "all weather", "all-season", "4seasons"]):
                return "🌦 Всесезонні"
            return "📦 Інші"

        df["season"] = df["name"].apply(get_season)
        season_stats = df.groupby("season")["qty"].sum().to_dict()

        def get_radius(size_str):
            match = re.search(r"R\d+", str(size_str), re.IGNORECASE)
            return match.group(0).upper() if match else "Інші"

        df["radius"] = df["size"].apply(get_radius)
        radius_stats = df.groupby("radius")["qty"].sum().to_dict()

        brands = [
            "Premiori", "Rosava", "Bridgestone", "Michelin", "Nokian", "Hankook",
            "Continental", "Goodyear", "Matador", "Barum", "Cordiant", "Tigar",
            "Kormoran", "Sailun", "Triangle", "Windforce", "Imperial", "Orium",
            "Falken", "Dunlop", "Pirelli", "Yokohama", "Kumho", "Nexen", "BFGoodrich",
            "Firestone", "Toyo", "Lassa", "Mastersteel", "Roadstone", "Aosen", "Estrada",
            "Powertrac", "Petlas", "Horizon", "Hifly",
        ]

        def get_brand(name):
            n = str(name)
            n_lower = n.lower()
            for b in brands:
                if b.lower() in n_lower:
                    return b
            for w in n.split():
                if w.lower() not in ["автошина", "шина", "комплект", "шт."] and len(w) > 2:
                    return w.capitalize()
            return "Інший"

        df["brand"] = df["name"].apply(get_brand)
        brand_stats = df.groupby("brand")["qty"].sum().to_dict()

        brand_size_df = df.groupby(["brand", "radius"])["qty"].sum().reset_index()
        brand_size_df = brand_size_df[brand_size_df["qty"] > 0].sort_values(by="qty", ascending=False)

        text = (
            "📊 **Зведена статистика складу шин**\n\n"
            f"📦 **Загалом на складі:** {total_qty} шт. ({total_positions} позицій)\n"
            f"⚠️ **Позицій з нульовим залишком:** {zero_qty}\n\n"
            "❄️ **По сезонності:**\n"
        )
        for season, q in season_stats.items():
            if q > 0:
                text += f"• {season}: {q} шт.\n"

        text += "\n⬡ **По радіусу:**\n"
        for rad, q in sorted(radius_stats.items()):
            if q > 0:
                text += f"• {rad}: {q} шт.\n"

        text += "\n🏭 **По виробниках:**\n"
        for brand, q in sorted(brand_stats.items(), key=lambda x: x[1], reverse=True):
            if q > 0:
                text += f"• {brand}: {q} шт.\n"

        text += "\n📌 **Топ комбінацій (Виробник + Радіус):**\n"
        for _, row in brand_size_df.head(10).iterrows():
            text += f"• {row['brand']} ({row['radius']}): {row['qty']} шт.\n"

        await update.message.reply_text(text, parse_mode="Markdown")
    except Exception as e:
        await update.message.reply_text(f"⚠️ Помилка формування статистики: {e}")


# ----------------- КОМАНДА /ADD -----------------
async def add_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw_args = " ".join(context.args).strip() if context.args else ""
    if not raw_args:
        await update.message.reply_text(
            "⚠️ **Формат команди /add:**\n"
            "`/add [палета] [артикул] [кількість]`\n\n"
            "Приклад: `/add 4 40745335 8` або `/add 4, 40745335, 8`",
            parse_mode="Markdown",
        )
        return

    tokens = [t.strip() for t in re.split(r"[\s,]+", raw_args) if t.strip()]
    if len(tokens) < 3:
        await update.message.reply_text("⚠️ Введіть 3 параметри: палету, артикул та кількість.")
        return

    pallet, code, qty_str = tokens[0], tokens[1], tokens[2]
    if not qty_str.isdigit():
        await update.message.reply_text("⚠️ Кількість повинна бути числом.")
        return

    qty = int(qty_str)
    item_data, err = add_tire_to_sheet(pallet, code, qty)
    if err:
        await update.message.reply_text(err, parse_mode="Markdown")
        return

    log_to_history(update.effective_user, item_data["code"], "add_new", 0, qty)
    text = (
        f"✅ **Позицію успішно додано!**\n\n"
        f"📍 Локація / Палета: **{item_data['pallet']}**\n"
        f"• Артикул: `{item_data['code']}`\n"
        f"• Розмір: {item_data['size']}\n"
        f"• Назва: {item_data['name']}\n"
        f"• Кількість: **{item_data['qty']} шт.**"
    )
    await update.message.reply_text(text, parse_mode="Markdown")


# ----------------- ПОШУК ФОТО В ПАПЦІ PHOTO -----------------
def get_tire_photo(name):
    photos_dir = "photo"
    if not os.path.exists(photos_dir):
        return None
    name_lower = str(name).lower()
    for filename in os.listdir(photos_dir):
        if filename.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".avif")):
            keyword = os.path.splitext(filename)[0].lower()
            if len(keyword) >= 3 and keyword in name_lower:
                return os.path.join(photos_dir, filename)
    return None


# ----------------- ВІДПРАВКА ЗНАЙДЕНИХ ТОВАРІВ -----------------
async def send_search_results(update: Update, results):
    if not results:
        return

    first_item = results[0]
    photo_path = get_tire_photo(first_item["name"])
    if photo_path and os.path.exists(photo_path):
        with open(photo_path, "rb") as photo_file:
            await update.message.reply_photo(
                photo=photo_file,
                caption=f"📷 **Фото моделі:** {first_item['name']}",
                parse_mode="Markdown",
            )

    for item in results:
        text = (
            f"📍 Локація / Палета: {item['pallet']}\n"
            f"• Артикул: {item['code']}\n"
            f"• Розмір: {item['size']}\n"
            f"• Назва: {item['name']}\n"
            f"• Кількість: {item['qty']} шт."
        )
        keyboard = [
            [
                InlineKeyboardButton("➖ 1", callback_data=f"dec_{item['row_index']}"),
                InlineKeyboardButton(f"К-сть: {item['qty']}", callback_data=f"set_{item['row_index']}"),
                InlineKeyboardButton("➕ 1", callback_data=f"inc_{item['row_index']}"),
            ]
        ]
        await update.message.reply_text(
            text=text,
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )


# ----------------- ОБРОБНИКИ ТЕЛЕГРАМ -----------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 Привіт! Я твій складський бот-помічник для обліку шин 🛞\n\n"
        "🔍 **Пошук:** надсилай артикул, текст, голос або сфотографуй цінник!\n"
        "➕ **Швидке додавання:** надсилай `+ 4 40745335 8` або `/add 4 40745335 8`\n"
        "📈 **Статистика:** команда `/stats`\n"
        "🎯 **Пауза та вікторина:** команда `/game`.",
        parse_mode="Markdown",
    )


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_data = context.user_data
    text_input = update.message.text.strip()

    if "waiting_for_row" in user_data:
        row_index = user_data.pop("waiting_for_row")
        if not text_input.isdigit():
            await update.message.reply_text("⚠️ Введіть числове значення для кількості:")
            user_data["waiting_for_row"] = row_index
            return

        new_qty = int(text_input)
        try:
            with _GS_LOCK:
                sheet = get_worksheet()
                current_qty_str = sheet.cell(row_index, 5).value
                current_qty = (
                    int(current_qty_str)
                    if current_qty_str and str(current_qty_str).isdigit()
                    else 0
                )
                sheet.update_cell(row_index, 5, new_qty)
                item_code = sheet.cell(row_index, 2).value
            log_to_history(update.effective_user, item_code, "set", current_qty, new_qty)
            await update.message.reply_text(
                f"✅ Встановлено нову кількість: *{new_qty} шт.* (Артикул: {item_code})",
                parse_mode="Markdown",
            )
        except Exception as e:
            await update.message.reply_text(f"⚠️ Помилка оновлення: {e}")
        return

    if text_input.startswith("+"):
        args_text = text_input[1:].strip()
        tokens = [t.strip() for t in re.split(r"[\s,]+", args_text) if t.strip()]
        if len(tokens) >= 3 and tokens[2].isdigit():
            pallet, code, qty = tokens[0], tokens[1], int(tokens[2])
            item_data, err = add_tire_to_sheet(pallet, code, qty)
            if err:
                await update.message.reply_text(err, parse_mode="Markdown")
                return
            log_to_history(update.effective_user, item_data["code"], "add_new", 0, qty)
            await update.message.reply_text(
                f"✅ **Позицію успішно додано!**\n\n"
                f"📍 Локація / Палета: **{item_data['pallet']}**\n"
                f"• Артикул: `{item_data['code']}`\n"
                f"• Розмір: {item_data['size']}\n"
                f"• Назва: {item_data['name']}\n"
                f"• Кількість: **{item_data['qty']} шт.**",
                parse_mode="Markdown",
            )
            return

    results = search_tires(text_input)
    if isinstance(results, str):
        await update.message.reply_text(results)
        return
    if not results:
        await update.message.reply_text(f"❌ За запитом «{text_input}» нічого не знайдено.")
        return
    await send_search_results(update, results)


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not OPENAI_API_KEY or OPENAI_API_KEY == "ТВІЙ_OPENAI_API_KEY":
        await update.message.reply_text("⚠️ OpenAI API ключ не налаштовано для розпізнавання фото.")
        return

    msg = await update.message.reply_text("🔍 Аналізую цінник і шукаю артикул...")
    photo_file = await update.message.photo[-1].get_file()
    file_path = "photo.jpg"
    await photo_file.download_to_drive(file_path)

    try:
        import base64

        with open(file_path, "rb") as image_file:
            base64_image = base64.b64encode(image_file.read()).decode("utf-8")

        client = openai.OpenAI(api_key=OPENAI_API_KEY)
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": "Знайди на цьому ціннику 8-значний артикул після слів 'арт.' або 'арт'. Поверни ТІЛЬКИ ці цифри і нічого більше. Якщо немає, поверни 0.",
                        },
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{base64_image}"},
                        },
                    ],
                }
            ],
            max_tokens=20,
        )
        extracted_code = response.choices[0].message.content.strip()
        await msg.edit_text(f"🏷 Розпізнано артикул: *{extracted_code}*", parse_mode="Markdown")

        results = search_tires(extracted_code)
        if isinstance(results, str):
            await update.message.reply_text(results)
            return
        if not results:
            await update.message.reply_text(f"❌ За артикулом «{extracted_code}» нічого не знайдено.")
            return
        await send_search_results(update, results)
    except Exception as e:
        await msg.edit_text(f"⚠️ Помилка обробки фото: {e}")
    finally:
        if os.path.exists(file_path):
            os.remove(file_path)


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    parts = (query.data or "").split("_")
    if len(parts) != 2:
        return
    action, row_index_str = parts
    row_index = int(row_index_str)

    if action == "set":
        context.user_data["waiting_for_row"] = row_index
        await query.message.reply_text(
            "⌨️ Надішліть у чат **нову точну кількість** (тільки число) для цього товару:",
            parse_mode="Markdown",
        )
        return

    try:
        with _GS_LOCK:
            sheet = get_worksheet()
            current_qty_str = sheet.cell(row_index, 5).value
            current_qty = (
                int(current_qty_str)
                if current_qty_str and str(current_qty_str).isdigit()
                else 0
            )
            if action == "inc":
                new_qty = current_qty + 1
            elif action == "dec":
                new_qty = max(0, current_qty - 1)
            else:
                return
            sheet.update_cell(row_index, 5, new_qty)
            item_code = sheet.cell(row_index, 2).value

        log_to_history(query.from_user, item_code, action, current_qty, new_qty)

        keyboard = [
            [
                InlineKeyboardButton("➖ 1", callback_data=f"dec_{row_index}"),
                InlineKeyboardButton(f"К-сть: {new_qty}", callback_data=f"set_{row_index}"),
                InlineKeyboardButton("➕ 1", callback_data=f"inc_{row_index}"),
            ]
        ]
        lines = (query.message.text or "").split("\n")
        for i, line in enumerate(lines):
            if line.startswith("• Кількість:"):
                lines[i] = f"• Кількість: {new_qty} шт."
        try:
            await query.edit_message_text(
                text="\n".join(lines), reply_markup=InlineKeyboardMarkup(keyboard)
            )
        except Exception:
            pass
    except Exception as e:
        await query.answer(f"⚠️ Помилка оновлення: {e}", show_alert=True)


async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not OPENAI_API_KEY or OPENAI_API_KEY == "ТВІЙ_OPENAI_API_KEY":
        await update.message.reply_text("⚠️ Голосовий пошук не налаштовано.")
        return

    msg = await update.message.reply_text("🎙 Розпізнаю голосове повідомлення...")
    voice_file = await context.bot.get_file(update.message.voice.file_id)
    file_path = "voice.ogg"
    await voice_file.download_to_drive(file_path)

    try:
        with open(file_path, "rb") as audio:
            transcript = openai.Audio.transcribe("whisper-1", audio, language="uk")
        recognized_text = transcript["text"]
        await msg.edit_text(f"🗣 Розпізнано: *«{recognized_text}»*", parse_mode="Markdown")

        results = search_tires(recognized_text)
        if isinstance(results, str):
            await update.message.reply_text(results)
            return
        if not results:
            await update.message.reply_text(f"❌ За запитом «{recognized_text}» нічого не знайдено.")
            return
        await send_search_results(update, results)
    except Exception as e:
        await msg.edit_text(f"⚠️ Помилка розпізнавання голосу: {e}")
    finally:
        if os.path.exists(file_path):
            os.remove(file_path)


# ----------------- ЗАПУСК -----------------
if __name__ == "__main__":
    app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(CommandHandler("add", add_command))

    register_pause_handlers(app, get_worksheet)

    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.add_handler(MessageHandler(filters.VOICE, handle_voice))
    app.add_handler(CallbackQueryHandler(handle_callback))

    app.add_error_handler(error_handler)

    print("🤖 Бот успішно запущений!")
    app.run_polling()
