import os
import random
import sqlite3
from datetime import datetime
from threading import Thread
from flask import Flask
import telebot

# ============================================================
# CẤU HÌNH
# ============================================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
PORT = int(os.getenv("PORT", 10000))
DB_FILE = "virtual_bank.db"

bot = telebot.TeleBot(BOT_TOKEN)
app = Flask(__name__)

# ============================================================
# FLASK HEALTH CHECK (Để Render không báo lỗi cổng)
# ============================================================
@app.route('/')
def index():
    return "Bot is running"

@app.route('/health')
def health():
    return "OK"

def run_flask():
    app.run(host="0.0.0.0", port=PORT, debug=False, use_reloader=False)

# ============================================================
# DATABASE (giữ nguyên logic cũ)
# ============================================================
conn = sqlite3.connect(DB_FILE, check_same_thread=False)
c = conn.cursor()
c.execute('''CREATE TABLE IF NOT EXISTS users (
    uid INTEGER PRIMARY KEY,
    owner TEXT,
    bank TEXT,
    account_no TEXT UNIQUE,
    balance INTEGER DEFAULT 0
)''')
c.execute('''CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid INTEGER,
    type TEXT,
    amount INTEGER,
    note TEXT,
    created_at TEXT
)''')
conn.commit()

BANK_PREFIX = {'MSB': '9704', 'BIDV': '9704'}

def generate_account(bank, length):
    if length < 10 or length > 15:
        return None
    prefix = BANK_PREFIX.get(bank, '9704')
    acc = prefix
    while len(acc) < length:
        acc += str(random.randint(0, 9))
    return acc[:length]

def unique_account(bank, length):
    while True:
        acc = generate_account(bank, length)
        c.execute("SELECT 1 FROM users WHERE account_no=?", (acc,))
        if not c.fetchone():
            return acc

def get_user(uid):
    c.execute("SELECT * FROM users WHERE uid=?", (uid,))
    return c.fetchone()

def get_balance(uid):
    c.execute("SELECT balance FROM users WHERE uid=?", (uid,))
    row = c.fetchone()
    return row[0] if row else 0

def add_history(uid, type_, amount, note):
    c.execute("INSERT INTO history(uid,type,amount,note,created_at) VALUES(?,?,?,?,?)",
              (uid, type_, amount, note, datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    conn.commit()

# ============================================================
# HANDLERS (giữ nguyên toàn bộ logic cũ của bạn)
# ============================================================
@bot.message_handler(commands=['start'])
def cmd_start(message):
    uid = message.from_user.id
    user = get_user(uid)
    if user:
        bot.reply_to(message,
            f"🏦 VIRTUAL BANK BOT\n\n"
            f"👤 Chủ TK: {user[1]}\n"
            f"🏛 Ngân hàng: {user[2]}\n"
            f"💳 Số TK: {user[3]}\n"
            f"💰 Số dư: {user[4]:,} VND\n\n"
            f"📌 /taotaikhoan <MSB|BIDV> <độ dài 10-15> <tên>\n"
            f"📌 /sodu - Xem số dư\n"
            f"📌 /naptien <số tiền>\n"
            f"📌 /ruttien <số tiền>\n"
            f"📌 /chuyentien <số TK> <số tiền>\n"
            f"📌 /lsgd - Lịch sử giao dịch"
        )
    else:
        bot.reply_to(message,
            "🏦 CHÀO MỪNG ĐẾN VIRTUAL BANK\n\n"
            "Bạn chưa có tài khoản.\n"
            "Gõ /taotaikhoan <MSB|BIDV> <độ dài 10-15> <Họ tên>\n"
            "Ví dụ: /taotaikhoan MSB 12 Nguyen Van A"
        )

@bot.message_handler(commands=['taotaikhoan'])
def cmd_create(message):
    uid = message.from_user.id
    if get_user(uid):
        bot.reply_to(message, "✅ Bạn đã có tài khoản rồi.")
        return
    parts = message.text.split()
    if len(parts) < 4:
        bot.reply_to(message, "Cú pháp: /taotaikhoan <MSB|BIDV> <độ dài 10-15> <Họ tên>")
        return
    bank = parts[1].upper()
    try:
        length = int(parts[2])
    except ValueError:
        bot.reply_to(message, "Độ dài phải là số từ 10 đến 15.")
        return
    owner = " ".join(parts[3:])
    if bank not in ('MSB', 'BIDV'):
        bot.reply_to(message, "Ngân hàng chỉ hỗ trợ MSB hoặc BIDV.")
        return
    acc = unique_account(bank, length)
    c.execute("INSERT INTO users(uid,owner,bank,account_no,balance) VALUES(?,?,?,?,0)",
              (uid, owner, bank, acc))
    conn.commit()
    bot.reply_to(message,
        f"🎉 TẠO TÀI KHOẢN THÀNH CÔNG!\n\n"
        f"👤 Chủ TK: {owner}\n"
        f"🏛 Ngân hàng: {bank}\n"
        f"💳 Số TK: {acc}\n"
        f"💰 Số dư: 0 VND"
    )

@bot.message_handler(commands=['sodu'])
def cmd_balance(message):
    uid = message.from_user.id
    user = get_user(uid)
    if not user:
        bot.reply_to(message, "❌ Chưa có tài khoản. Gõ /taotaikhoan để tạo.")
        return
    bot.reply_to(message, f"💰 Số dư: {user[4]:,} VND\n💳 STK: {user[3]}")

@bot.message_handler(commands=['naptien'])
def cmd_deposit(message):
    uid = message.from_user.id
    user = get_user(uid)
    if not user:
        bot.reply_to(message, "❌ Chưa có tài khoản.")
        return
    try:
        amount = int(message.text.split()[1])
        if amount <= 0: raise ValueError
    except (IndexError, ValueError):
        bot.reply_to(message, "Cú pháp: /naptien <số tiền>")
        return
    c.execute("UPDATE users SET balance=balance+? WHERE uid=?", (amount, uid))
    add_history(uid, 'nap', amount, 'Nạp tiền')
    conn.commit()
    bot.reply_to(message, f"✅ Đã nạp {amount:,} VND.\n💰 Số dư: {get_balance(uid):,} VND")

@bot.message_handler(commands=['ruttien'])
def cmd_withdraw(message):
    uid = message.from_user.id
    user = get_user(uid)
    if not user:
        bot.reply_to(message, "❌ Chưa có tài khoản.")
        return
    try:
        amount = int(message.text.split()[1])
        if amount <= 0: raise ValueError
    except (IndexError, ValueError):
        bot.reply_to(message, "Cú pháp: /ruttien <số tiền>")
        return
    if get_balance(uid) < amount:
        bot.reply_to(message, "❌ Số dư không đủ.")
        return
    c.execute("UPDATE users SET balance=balance-? WHERE uid=?", (amount, uid))
    add_history(uid, 'rut', amount, 'Rút tiền')
    conn.commit()
    bot.reply_to(message, f"✅ Đã rút {amount:,} VND.\n💰 Số dư: {get_balance(uid):,} VND")

@bot.message_handler(commands=['chuyentien'])
def cmd_transfer(message):
    uid = message.from_user.id
    user = get_user(uid)
    if not user:
        bot.reply_to(message, "❌ Chưa có tài khoản.")
        return
    parts = message.text.split()
    if len(parts) < 3:
        bot.reply_to(message, "Cú pháp: /chuyentien <số TK nhận> <số tiền>")
        return
    try:
        to_acc = parts[1]
        amount = int(parts[2])
    except ValueError:
        bot.reply_to(message, "Số tiền không hợp lệ.")
        return
    c.execute("SELECT uid, owner FROM users WHERE account_no=?", (to_acc,))
    to_user = c.fetchone()
    if not to_user:
        bot.reply_to(message, "❌ Số TK nhận không tồn tại.")
        return
    if to_user[0] == uid:
        bot.reply_to(message, "❌ Không thể tự chuyển cho mình.")
        return
    if get_balance(uid) < amount:
        bot.reply_to(message, "❌ Số dư không đủ.")
        return
    c.execute("UPDATE users SET balance=balance-? WHERE uid=?", (amount, uid))
    c.execute("UPDATE users SET balance=balance+? WHERE uid=?", (amount, to_user[0]))
    add_history(uid, 'chuyen_di', amount, f'Đến {to_acc}')
    add_history(to_user[0], 'chuyen_den', amount, f'Từ {user[3]}')
    conn.commit()
    bot.reply_to(message, f"✅ Đã chuyển {amount:,} VND đến {to_acc} ({to_user[1]}).\n💰 Số dư: {get_balance(uid):,} VND")

@bot.message_handler(commands=['lsgd'])
def cmd_history(message):
    uid = message.from_user.id
    c.execute("SELECT type, amount, note, created_at FROM history WHERE uid=? ORDER BY id DESC LIMIT 10", (uid,))
    rows = c.fetchall()
    if not rows:
        bot.reply_to(message, "📭 Chưa có giao dịch nào.")
        return
    text = "📋 LỊCH SỬ GIAO DỊCH (10 gần nhất)\n\n"
    for r in rows:
        text += f"🔹 {r[0].upper()}: {r[1]:,} VND\n   📝 {r[2]}\n   🕐 {r[3]}\n\n"
    bot.reply_to(message, text)

# ============================================================
# KHỞI CHẠY SONG SONG
# ============================================================
if __name__ == "__main__":
    # Chạy Flask trong thread riêng để Render thấy cổng
    Thread(target=run_flask, daemon=True).start()
    print(f"Flask đang chạy trên cổng {PORT}")
    print("Bot đang chạy...")
    bot.polling(none_stop=True)