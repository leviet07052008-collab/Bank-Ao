import os
import random
import sqlite3
import hmac
import hashlib
import json
import re
import base64
import requests
from datetime import datetime
from threading import Thread
from flask import Flask, request
import telebot
from telebot import types

# ============================================================
# CẤU HÌNH
# ============================================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
APIPAY_ACCESS_KEY = os.getenv("APIPAY_ACCESS_KEY", "")
APIPAY_SECRET_KEY = os.getenv("APIPAY_SECRET_KEY", "")
APIPAY_BANK_PUBLIC_ID = os.getenv("APIPAY_BANK_PUBLIC_ID", "cmxr06q3x1kl801nqrxf3b57f")
APIPAY_WEBHOOK_SECRET = os.getenv("APIPAY_WEBHOOK_SECRET", "")
APIPAY_BASE_URL = "https://app.apipay.vn/v1"

PORT = int(os.getenv("PORT", 10000))
DB_FILE = "virtual_bank.db"

REAL_BANK_INFO = {
    "MSB": {"account_no": "0364854825", "account_name": "NGUYEN VAN A"},
    "BIDV": {"account_no": "1234567890", "account_name": "NGUYEN VAN A"}
}

bot = telebot.TeleBot(BOT_TOKEN)
app = Flask(__name__)

# ============================================================
# DATABASE
# ============================================================
conn = sqlite3.connect(DB_FILE, check_same_thread=False)
c = conn.cursor()

c.execute('''CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid INTEGER,
    owner TEXT,
    bank TEXT,
    account_no TEXT UNIQUE,
    balance INTEGER DEFAULT 0,
    real_bank TEXT,
    real_account TEXT,
    va_number TEXT,
    va_status TEXT DEFAULT 'pending'
)''')

c.execute('''CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_no TEXT,
    type TEXT,
    amount INTEGER,
    note TEXT,
    created_at TEXT
)''')

c.execute('''CREATE TABLE IF NOT EXISTS withdrawals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_no TEXT,
    amount INTEGER,
    real_bank TEXT,
    real_account TEXT,
    status TEXT DEFAULT 'pending',
    created_at TEXT
)''')
conn.commit()

try:
    c.execute("ALTER TABLE accounts ADD COLUMN va_number TEXT")
    conn.commit()
except Exception:
    pass
try:
    c.execute("ALTER TABLE accounts ADD COLUMN va_status TEXT DEFAULT 'pending'")
    conn.commit()
except Exception:
    pass

BANK_PREFIX = {'BIDV': '970418', 'MSB': '970426'}
SUPPORTED_BANKS = ('BIDV', 'MSB')

def now(): return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def generate_account(bank, length):
    if bank == 'MSB':
        if length not in (13, 16): return None
        prefix = BANK_PREFIX['MSB']
    elif bank == 'BIDV':
        if length < 10 or length > 15: return None
        prefix = BANK_PREFIX['BIDV']
    else:
        return None
    if len(prefix) >= length: return None
    acc = prefix
    while len(acc) < length: acc += str(random.randint(0, 9))
    return acc[:length]

def unique_account(bank, length):
    while True:
        acc = generate_account(bank, length)
        if not acc: return None
        c.execute("SELECT 1 FROM accounts WHERE account_no=?", (acc,))
        if not c.fetchone(): return acc

def get_account(account_no):
    c.execute("SELECT * FROM accounts WHERE account_no=?", (account_no,))
    return c.fetchone()

def get_account_by_va(va_number):
    c.execute("SELECT * FROM accounts WHERE va_number=?", (va_number,))
    return c.fetchone()

def get_accounts_by_uid(uid):
    c.execute("SELECT * FROM accounts WHERE uid=?", (uid,))
    return c.fetchall()

def get_balance(account_no):
    c.execute("SELECT balance FROM accounts WHERE account_no=?", (account_no,))
    row = c.fetchone()
    return row[0] if row else 0

def add_history(account_no, type_, amount, note):
    c.execute("INSERT INTO history(account_no,type,amount,note,created_at) VALUES(?,?,?,?,?)",
              (account_no, type_, amount, note, now()))
    conn.commit()

# ============================================================
# TẠO PAYMENT REQUEST (THỬ TRUYỀN vaNumber TÙY CHỈNH)
# ============================================================
def create_payment_request(bank_public_id, amount, content, custom_va=None):
    if not APIPAY_ACCESS_KEY or not APIPAY_SECRET_KEY:
        print("LỖI: Thiếu APIPAY_ACCESS_KEY hoặc APIPAY_SECRET_KEY")
        return None

    auth = base64.b64encode(f"{APIPAY_ACCESS_KEY}:{APIPAY_SECRET_KEY}".encode()).decode()
    headers = {
        "Authorization": f"Bearer {auth}",
        "Content-Type": "application/json"
    }
    payload = {
        "bankPublicId": bank_public_id,
        "amount": str(amount),
        "content": content
    }
    # Thử truyền số VA tùy chỉnh nếu có
    if custom_va:
        payload["vaNumber"] = custom_va
        payload["orderCode"] = custom_va

    url = f"{APIPAY_BASE_URL}/client/payment-requests"
    print(f"Gọi ApiPay: {url} | payload={payload}")
    try:
        r = requests.post(url, json=payload, headers=headers, timeout=15)
        print(f"ApiPay response: {r.status_code} {r.text}")
        if r.status_code in (200, 201):
            data = r.json().get("data", {})
            return {
                "vaNumber": data.get("accountNumber") or data.get("vaNumber") or custom_va,
                "payUrl": data.get("payUrl"),
                "qrUrl": data.get("qrUrl"),
                "raw": data
            }
    except Exception as e:
        print("Lỗi tạo payment request:", e)
    return None

# ============================================================
# WEBHOOK APIPAY
# ============================================================
def verify_signature(raw_body: bytes, signature: str, secret: str) -> bool:
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    sig = signature.replace("sha256=", "") if signature else ""
    return hmac.compare_digest(expected, sig)

@app.route('/webhook/apipay', methods=['POST'])
def apipay_webhook():
    raw_body = request.get_data()
    signature = request.headers.get('ApiPay-Signature', '')
    if not verify_signature(raw_body, signature, APIPAY_WEBHOOK_SECRET):
        return {"error": "Invalid signature"}, 401

    try:
        payload = json.loads(raw_body.decode('utf-8'))
    except Exception:
        return {"error": "Invalid JSON"}, 400

    if payload.get("sandbox"):
        return {"received": True}, 200

    event = payload.get("event", "")
    data = payload.get("data", {})

    if event == "transaction.in":
        amount = int(data.get("amount", 0))
        va_number = data.get("vaNumber")

        if va_number:
            acc = get_account_by_va(va_number)
            if acc:
                c.execute("UPDATE accounts SET balance=balance+? WHERE va_number=?", (amount, va_number))
                add_history(acc[4], 'nap_auto', amount, f'Nạp tự động qua VA {va_number}')
                conn.commit()
                bot.send_message(acc[1],
                    f"✅ ĐÃ NHẬN TIỀN TỰ ĐỘNG\n"
                    f"💳 VA: {va_number}\n"
                    f"💰 +{amount:,} VND\n"
                    f"💰 Số dư mới: {get_balance(acc[4]):,} VND"
                )
                return {"received": True}, 200

        content = data.get("content", "")
        match = re.search(r'NAP\s*(\d{10,16})', content.upper())
        if match:
            acc_ao = match.group(1)
            acc = get_account(acc_ao)
            if acc:
                c.execute("UPDATE accounts SET balance=balance+? WHERE account_no=?", (amount, acc_ao))
                add_history(acc_ao, 'nap_auto', amount, 'Nạp tự động qua nội dung NAP')
                conn.commit()
                bot.send_message(acc[1],
                    f"✅ ĐÃ NHẬN TIỀN TỰ ĐỘNG\n💳 STK ảo: {acc_ao}\n💰 +{amount:,} VND"
                )
                return {"received": True}, 200

    return {"received": True}, 200

# ============================================================
# FLASK HEALTH CHECK
# ============================================================
@app.route('/')
def index(): return "Bot is running"
@app.route('/health')
def health(): return "OK"

def run_flask():
    app.run(host="0.0.0.0", port=PORT, debug=False, use_reloader=False)

# ============================================================
# HANDLERS BOT
# ============================================================
@bot.message_handler(commands=['start'])
def cmd_start(message):
    uid = message.from_user.id
    accs = get_accounts_by_uid(uid)
    if accs:
        text = f"🏦 VIRTUAL BANK BOT\n👤 Bạn có {len(accs)} tài khoản ảo:\n\n"
        for a in accs:
            va = a[8] if len(a) > 8 and a[8] else "Chưa có VA"
            status = a[9] if len(a) > 9 and a[9] else "pending"
            text += f"💳 {a[4]} ({a[3]}) | 💰 {a[5]:,} VND\n🏦 VA: {va} [{status}]\n"
        text += (
            "\n📌 /taotaikhoan <BIDV|MSB> <độ dài> <Họ tên>\n"
            "📌 /taova <STK_ảo>\n"
            "📌 /sodu <STK_ảo>\n"
            "📌 /lienket <STK ảo> <STK thật> <BIDV|MSB>\n"
            "📌 /ruttien <STK_ảo> <số tiền>\n"
            "📌 /chuyentien <STK ảo nguồn> <STK ảo nhận> <số tiền>\n"
            "📌 /lsgd <STK_ảo>\n"
            "📌 /danhsach"
        )
        bot.reply_to(message, text)
    else:
        bot.reply_to(message,
            "🏦 CHÀO MỪNG ĐẾN VIRTUAL BANK\n\n"
            "Bạn chưa có tài khoản ảo.\n"
            "Gõ /taotaikhoan <BIDV|MSB> <độ dài> <Họ tên>\n"
            "Ví dụ: /taotaikhoan BIDV 12 Nguyen Van A"
        )

@bot.message_handler(commands=['taotaikhoan'])
def cmd_create(message):
    uid = message.from_user.id
    parts = message.text.split()
    if len(parts) < 4:
        bot.reply_to(message, "Cú pháp: /taotaikhoan <BIDV|MSB> <độ dài> <Họ tên>")
        return
    bank = parts[1].upper()
    try: length = int(parts[2])
    except ValueError:
        bot.reply_to(message, "Độ dài phải là số.")
        return
    owner = " ".join(parts[3:])
    if bank not in SUPPORTED_BANKS:
        bot.reply_to(message, "Chỉ hỗ trợ BIDV hoặc MSB.")
        return
    if bank == 'BIDV' and not (10 <= length <= 15):
        bot.reply_to(message, "BIDV chỉ hỗ trợ độ dài từ 10 đến 15 số.")
        return
    if bank == 'MSB' and length not in (13, 16):
        bot.reply_to(message, "MSB chỉ hỗ trợ độ dài 13 hoặc 16 số.")
        return

    acc = unique_account(bank, length)
    if not acc:
        bot.reply_to(message, "Không thể sinh số tài khoản hợp lệ.")
        return

    c.execute("INSERT INTO accounts(uid,owner,bank,account_no,balance,va_status) VALUES(?,?,?,?,0,'pending')",
              (uid, owner, bank, acc))
    conn.commit()

    # Gọi ApiPay tạo payment request với VA tùy chỉnh = acc
    pr = create_payment_request(
        bank_public_id=APIPAY_BANK_PUBLIC_ID,
        amount=10000,
        content=acc,
        custom_va=acc
    )
    if pr:
        va_number = pr.get("vaNumber")
        pay_url = pr.get("payUrl")
        qr_url = pr.get("qrUrl")
        c.execute("UPDATE accounts SET va_number=?, va_status='active' WHERE account_no=?", (va_number, acc))
        conn.commit()
        bot.reply_to(message,
            f"🎉 TẠO TÀI KHOẢN ẢO THÀNH CÔNG!\n\n"
            f"👤 Chủ TK: {owner}\n"
            f"🏛 Ngân hàng: {bank}\n"
            f"💳 Số TK ảo (nội bộ): {acc}\n"
            f"🏦 Số VA nhận tiền: {va_number}\n"
            f"🔗 Link thanh toán: {pay_url}\n"
            f"📱 QR: {qr_url}\n\n"
            f"👉 Chuyển tiền vào VA hoặc quét QR để nạp."
        )
    else:
        bot.reply_to(message,
            f"⚠️ ĐÃ TẠO TÀI KHOẢN ẢO NHƯNG CHƯA TẠO ĐƯỢC PAYMENT REQUEST\n\n"
            f"👤 Chủ TK: {owner}\n"
            f"🏛 Ngân hàng: {bank}\n"
            f"💳 Số TK ảo: {acc}\n"
            f"💰 Số dư: 0 VND\n\n"
            f"👉 Dùng /taova {acc} để thử tạo lại."
        )

@bot.message_handler(commands=['taova'])
def cmd_create_va(message):
    uid = message.from_user.id
    parts = message.text.split()
    if len(parts) < 2:
        bot.reply_to(message, "Cú pháp: /taova <STK_ảo>")
        return
    acc_ao = parts[1]
    acc = get_account(acc_ao)
    if not acc or acc[1] != uid:
        bot.reply_to(message, "❌ STK ảo không hợp lệ hoặc không thuộc về bạn.")
        return
    if len(acc) > 8 and acc[8]:
        bot.reply_to(message, f"✅ VA đã tồn tại: {acc[8]}")
        return

    pr = create_payment_request(
        bank_public_id=APIPAY_BANK_PUBLIC_ID,
        amount=10000,
        content=acc_ao,
        custom_va=acc_ao
    )
    if pr:
        va_number = pr.get("vaNumber")
        pay_url = pr.get("payUrl")
        qr_url = pr.get("qrUrl")
        c.execute("UPDATE accounts SET va_number=?, va_status='active' WHERE account_no=?", (va_number, acc_ao))
        conn.commit()
        bot.reply_to(message,
            f"✅ ĐÃ TẠO VA THÀNH CÔNG\n\n"
            f"💳 STK ảo: {acc_ao}\n"
            f"🏦 Số VA nhận tiền: {va_number}\n"
            f"🔗 Link thanh toán: {pay_url}\n"
            f"📱 QR: {qr_url}"
        )
    else:
        bot.reply_to(message, "❌ Không thể tạo VA. Kiểm tra log Render hoặc cấu hình ApiPay.")

@bot.message_handler(commands=['danhsach'])
def cmd_list(message):
    uid = message.from_user.id
    accs = get_accounts_by_uid(uid)
    if not accs:
        bot.reply_to(message, "❌ Bạn chưa có tài khoản ảo nào.")
        return
    text = "📋 DANH SÁCH TÀI KHOẢN ẢO\n\n"
    for a in accs:
        real = f"{a[6]} ({a[7]})" if a[6] and a[7] else "Chưa liên kết"
        va = a[8] if len(a) > 8 and a[8] else "Chưa có VA"
        status = a[9] if len(a) > 9 and a[9] else "pending"
        text += (
            f"💳 STK ảo: {a[4]} | {a[3]}\n"
            f"👤 {a[2]}\n"
            f"💰 {a[5]:,} VND\n"
            f"🏦 VA: {va} [{status}]\n"
            f"🏦 TK thật: {real}\n\n"
        )
    bot.reply_to(message, text)

@bot.message_handler(commands=['lienket'])
def cmd_link(message):
    uid = message.from_user.id
    parts = message.text.split()
    if len(parts) < 4:
        bot.reply_to(message, "Cú pháp: /lienket <STK ảo> <STK thật> <BIDV|MSB>")
        return
    acc_ao, real_acc, real_bank = parts[1], parts[2], parts[3].upper()
    if real_bank not in SUPPORTED_BANKS:
        bot.reply_to(message, "Chỉ hỗ trợ BIDV hoặc MSB.")
        return
    acc = get_account(acc_ao)
    if not acc or acc[1] != uid:
        bot.reply_to(message, "❌ STK ảo không hợp lệ.")
        return
    c.execute("UPDATE accounts SET real_bank=?, real_account=? WHERE account_no=?",
              (real_bank, real_acc, acc_ao))
    conn.commit()
    bot.reply_to(message, f"✅ ĐÃ LIÊN KẾT\n💳 STK ảo: {acc_ao}\n🏛 {real_bank}: {real_acc}")

@bot.message_handler(commands=['sodu'])
def cmd_balance(message):
    uid = message.from_user.id
    parts = message.text.split()
    if len(parts) < 2:
        bot.reply_to(message, "Cú pháp: /sodu <STK ảo>")
        return
    acc_ao = parts[1]
    acc = get_account(acc_ao)
    if not acc or acc[1] != uid:
        bot.reply_to(message, "❌ STK ảo không hợp lệ.")
        return
    va = acc[8] if len(acc) > 8 and acc[8] else "Chưa có VA"
    status = acc[9] if len(acc) > 9 and acc[9] else "pending"
    bot.reply_to(message,
        f"💳 STK ảo: {acc[4]} ({acc[3]})\n"
        f"👤 Chủ TK: {acc[2]}\n"
        f"💰 Số dư ảo: {acc[5]:,} VND\n"
        f"🏦 VA: {va} [{status}]"
    )

@bot.message_handler(commands=['ruttien'])
def cmd_withdraw(message):
    uid = message.from_user.id
    parts = message.text.split()
    if len(parts) < 3:
        bot.reply_to(message, "Cú pháp: /ruttien <STK ảo> <số tiền>")
        return
    acc_ao = parts[1]
    try:
        amount = int(parts[2])
        if amount <= 0: raise ValueError
    except ValueError:
        bot.reply_to(message, "Số tiền không hợp lệ.")
        return
    acc = get_account(acc_ao)
    if not acc or acc[1] != uid:
        bot.reply_to(message, "❌ STK ảo không hợp lệ.")
        return
    if not acc[7] or not acc[6]:
        bot.reply_to(message, "❌ Chưa liên kết TK thật. Dùng /lienket")
        return
    if get_balance(acc_ao) < amount:
        bot.reply_to(message, "❌ Số dư ảo không đủ.")
        return

    c.execute("UPDATE accounts SET balance=balance-? WHERE account_no=?", (amount, acc_ao))
    c.execute("INSERT INTO withdrawals(account_no,amount,real_bank,real_account,status,created_at) VALUES(?,?,?,?,'pending',?)",
              (acc_ao, amount, acc[6], acc[7], now()))
    wid = c.lastrowid
    add_history(acc_ao, 'rut_cho_duyet', amount, f'Chờ duyệt về {acc[7]} ({acc[6]})')
    conn.commit()

    bot.reply_to(message,
        f"⏳ YÊU CẦU RÚT TIỀN ĐÃ GỬI\n"
        f"💳 STK ảo: {acc_ao}\n💰 {amount:,} VND\n"
        f"🏛 {acc[6]}: {acc[7]}\n🆔 #{wid}"
    )

    markup = types.InlineKeyboardMarkup()
    markup.add(
        types.InlineKeyboardButton("✅ DUYỆT", callback_data=f"approve_{wid}"),
        types.InlineKeyboardButton("❌ TỪ CHỐI", callback_data=f"reject_{wid}")
    )
    admin_text = (
        f"🔔 YÊU CẦU RÚT TIỀN #{wid}\n\n"
        f"👤 User ID: {uid}\n💳 STK ảo: {acc_ao}\n👤 Chủ TK: {acc[2]}\n"
        f"💰 {amount:,} VND\n🏛 {acc[6]}: {acc[7]}\n🕐 {now()}"
    )
    try:
        bot.send_message(ADMIN_ID, admin_text, reply_markup=markup)
    except Exception as e:
        print("Không gửi được cho Admin:", e)

@bot.callback_query_handler(func=lambda call: call.data.startswith(("approve_", "reject_")))
def handle_admin_action(call):
    if call.from_user.id != ADMIN_ID:
        bot.answer_callback_query(call.id, "Bạn không có quyền duyệt!")
        return
    action, wid_str = call.data.split("_")
    wid = int(wid_str)
    c.execute("SELECT account_no, amount, real_bank, real_account, status FROM withdrawals WHERE id=?", (wid,))
    w = c.fetchone()
    if not w or w[4] != 'pending':
        bot.answer_callback_query(call.id, "Không tìm thấy hoặc đã xử lý.")
        return
    acc_ao, amount, real_bank, real_account = w[0], w[1], w[2], w[3]
    acc = get_account(acc_ao)
    uid = acc[1] if acc else None

    if action == "approve":
        c.execute("UPDATE withdrawals SET status='approved' WHERE id=?", (wid,))
        add_history(acc_ao, 'rut_duyet', amount, f'Đã duyệt về {real_account}')
        conn.commit()
        bot.edit_message_text(f"✅ ĐÃ DUYỆT #{wid}\n💰 {amount:,} -> {real_account} ({real_bank})",
                              call.message.chat.id, call.message.message_id)
        if uid:
            bot.send_message(uid, f"✅ YÊU CẦU #{wid} ĐÃ DUYỆT\n💰 {amount:,} VND -> {real_account}")
    else:
        c.execute("UPDATE withdrawals SET status='rejected' WHERE id=?", (wid,))
        c.execute("UPDATE accounts SET balance=balance+? WHERE account_no=?", (amount, acc_ao))
        add_history(acc_ao, 'rut_tuchoi', amount, 'Bị từ chối, hoàn tiền ảo')
        conn.commit()
        bot.edit_message_text(f"❌ ĐÃ TỪ CHỐI #{wid}\n💰 {amount:,} hoàn lại số dư ảo.",
                              call.message.chat.id, call.message.message_id)
        if uid:
            bot.send_message(uid, f"❌ YÊU CẦU #{wid} BỊ TỪ CHỐI\n💰 {amount:,} VND đã hoàn lại.")
    bot.answer_callback_query(call.id)

@bot.message_handler(commands=['chuyentien'])
def cmd_transfer(message):
    uid = message.from_user.id
    parts = message.text.split()
    if len(parts) < 4:
        bot.reply_to(message, "Cú pháp: /chuyentien <STK ảo nguồn> <STK ảo nhận> <số tiền>")
        return
    from_acc, to_acc = parts[1], parts[2]
    try:
        amount = int(parts[3])
        if amount <= 0: raise ValueError
    except ValueError:
        bot.reply_to(message, "Số tiền không hợp lệ.")
        return
    from_obj = get_account(from_acc)
    to_obj = get_account(to_acc)
    if not from_obj or from_obj[1] != uid:
        bot.reply_to(message, "❌ STK ảo nguồn không hợp lệ.")
        return
    if not to_obj:
        bot.reply_to(message, "❌ STK ảo nhận không tồn tại.")
        return
    if from_acc == to_acc:
        bot.reply_to(message, "❌ Không thể tự chuyển cho chính mình.")
        return
    if get_balance(from_acc) < amount:
        bot.reply_to(message, "❌ Số dư ảo không đủ.")
        return
    c.execute("UPDATE accounts SET balance=balance-? WHERE account_no=?", (amount, from_acc))
    c.execute("UPDATE accounts SET balance=balance+? WHERE account_no=?", (amount, to_acc))
    add_history(from_acc, 'chuyen_di', amount, f'Đến {to_acc}')
    add_history(to_acc, 'chuyen_den', amount, f'Từ {from_acc}')
    conn.commit()
    bot.reply_to(message, f"✅ ĐÃ CHUYỂN {amount:,} VND\nTừ: {from_acc}\nĐến: {to_acc}")

@bot.message_handler(commands=['lsgd'])
def cmd_history(message):
    uid = message.from_user.id
    parts = message.text.split()
    if len(parts) < 2:
        bot.reply_to(message, "Cú pháp: /lsgd <STK ảo>")
        return
    acc_ao = parts[1]
    acc = get_account(acc_ao)
    if not acc or acc[1] != uid:
        bot.reply_to(message, "❌ STK ảo không hợp lệ.")
        return
    c.execute("SELECT type, amount, note, created_at FROM history WHERE account_no=? ORDER BY id DESC LIMIT 10", (acc_ao,))
    rows = c.fetchall()
    if not rows:
        bot.reply_to(message, "📭 Chưa có giao dịch nào.")
        return
    text = f"📋 LỊCH SỬ {acc_ao}\n\n"
    for r in rows:
        text += f"🔹 {r[0].upper()}: {r[1]:,} VND\n📝 {r[2]}\n🕐 {r[3]}\n\n"
    bot.reply_to(message, text)

# ============================================================
# CHẠY
# ============================================================
if __name__ == "__main__":
    Thread(target=run_flask, daemon=True).start()
    print(f"Flask chạy trên cổng {PORT}")
    print("Bot đang chạy...")
    bot.polling(none_stop=True)