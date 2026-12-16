import os
import random
import sqlite3
from datetime import datetime
from threading import Thread
from flask import Flask
import telebot
from telebot import types

# ============================================================
# CẤU HÌNH
# ============================================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
ADMIN_ID = int(os.getenv("ADMIN_ID", "123456789"))  # ID Telegram của chủ bot
PORT = int(os.getenv("PORT", 10000))
DB_FILE = "virtual_bank.db"

# Thông tin tài khoản thật để nhận nạp tiền
REAL_BANK_INFO = {
    "MSB": {"account_no": "3107052008", "account_name": "LE QUOC VIET"},
    "BIDV": {"account_no": "1234567890", "account_name": "NGUYEN VAN A"}
}

bot = telebot.TeleBot(BOT_TOKEN)
app = Flask(__name__)

@app.route('/')
def index(): return "Bot is running"
@app.route('/health')
def health(): return "OK"

def run_flask():
    app.run(host="0.0.0.0", port=PORT, debug=False, use_reloader=False)

# ============================================================
# DATABASE
# ============================================================
conn = sqlite3.connect(DB_FILE, check_same_thread=False)
c = conn.cursor()

c.execute('''CREATE TABLE IF NOT EXISTS users (
    uid INTEGER PRIMARY KEY,
    owner TEXT,
    bank TEXT,
    account_no TEXT UNIQUE,
    balance INTEGER DEFAULT 0,
    real_bank TEXT,
    real_account TEXT
)''')

c.execute('''CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid INTEGER,
    type TEXT,
    amount INTEGER,
    note TEXT,
    created_at TEXT
)''')

# Bảng yêu cầu rút tiền chờ duyệt
c.execute('''CREATE TABLE IF NOT EXISTS withdrawals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid INTEGER,
    amount INTEGER,
    real_bank TEXT,
    real_account TEXT,
    status TEXT DEFAULT 'pending',
    created_at TEXT
)''')
conn.commit()

# Bổ sung cột nếu bảng users cũ chưa có
try:
    c.execute("ALTER TABLE users ADD COLUMN real_bank TEXT")
    c.execute("ALTER TABLE users ADD COLUMN real_account TEXT")
    conn.commit()
except Exception:
    pass

BANK_PREFIX = {'MSB': '9704', 'BIDV': '9704'}

def now(): return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def generate_account(bank, length):
    if length < 10 or length > 15: return None
    prefix = BANK_PREFIX.get(bank, '9704')
    acc = prefix
    while len(acc) < length: acc += str(random.randint(0, 9))
    return acc[:length]

def unique_account(bank, length):
    while True:
        acc = generate_account(bank, length)
        c.execute("SELECT 1 FROM users WHERE account_no=?", (acc,))
        if not c.fetchone(): return acc

def get_user(uid):
    c.execute("SELECT * FROM users WHERE uid=?", (uid,))
    return c.fetchone()

def get_balance(uid):
    c.execute("SELECT balance FROM users WHERE uid=?", (uid,))
    row = c.fetchone()
    return row[0] if row else 0

def add_history(uid, type_, amount, note):
    c.execute("INSERT INTO history(uid,type,amount,note,created_at) VALUES(?,?,?,?,?)",
              (uid, type_, amount, note, now()))
    conn.commit()

# ============================================================
# HANDLERS NGƯỜI DÙNG
# ============================================================
@bot.message_handler(commands=['start'])
def cmd_start(message):
    uid = message.from_user.id
    user = get_user(uid)
    if user:
        real_info = f"\n🏦 TK thật: {user[6]} ({user[5]})" if user[5] and user[6] else "\n🏦 TK thật: Chưa liên kết"
        bot.reply_to(message,
            f"🏦 VIRTUAL BANK BOT\n\n"
            f"👤 Chủ TK ảo: {user[1]}\n"
            f"🏛 Ngân hàng ảo: {user[2]}\n"
            f"💳 Số TK ảo: {user[3]}\n"
            f"💰 Số dư ảo: {user[4]:,} VND{real_info}\n\n"
            f"📌 /taotaikhoan <MSB|BIDV> <10-15> <Họ tên>\n"
            f"📌 /lienket <STK thật> <MSB|BIDV>\n"
            f"📌 /sodu\n"
            f"📌 /naptien <số tiền>\n"
            f"📌 /xacnhan_nap <số tiền>\n"
            f"📌 /ruttien <số tiền>\n"
            f"📌 /chuyentien <STK ảo> <số tiền>\n"
            f"📌 /lsgd"
        )
    else:
        bot.reply_to(message,
            "🏦 CHÀO MỪNG ĐẾN VIRTUAL BANK\n\n"
            "Bạn chưa có tài khoản ảo.\n"
            "Gõ /taotaikhoan <MSB|BIDV> <độ dài 10-15> <Họ tên>\n"
            "Ví dụ: /taotaikhoan MSB 12 Nguyen Van A"
        )

@bot.message_handler(commands=['taotaikhoan'])
def cmd_create(message):
    uid = message.from_user.id
    if get_user(uid):
        bot.reply_to(message, "✅ Bạn đã có tài khoản ảo rồi.")
        return
    parts = message.text.split()
    if len(parts) < 4:
        bot.reply_to(message, "Cú pháp: /taotaikhoan <MSB|BIDV> <độ dài 10-15> <Họ tên>")
        return
    bank = parts[1].upper()
    try: length = int(parts[2])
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
        f"🎉 TẠO TÀI KHOẢN ẢO THÀNH CÔNG!\n\n"
        f"👤 Chủ TK: {owner}\n"
        f"🏛 Ngân hàng: {bank}\n"
        f"💳 Số TK ảo: {acc}\n"
        f"💰 Số dư: 0 VND\n\n"
        f"👉 Dùng /lienket <STK thật> <MSB|BIDV> để gắn tài khoản ngân hàng thật."
    )

@bot.message_handler(commands=['lienket'])
def cmd_link(message):
    uid = message.from_user.id
    user = get_user(uid)
    if not user:
        bot.reply_to(message, "❌ Chưa có tài khoản ảo.")
        return
    parts = message.text.split()
    if len(parts) < 3:
        bot.reply_to(message, "Cú pháp: /lienket <STK thật> <MSB|BIDV>")
        return
    real_acc = parts[1]
    real_bank = parts[2].upper()
    if real_bank not in ('MSB', 'BIDV'):
        bot.reply_to(message, "Chỉ hỗ trợ MSB hoặc BIDV.")
        return
    c.execute("UPDATE users SET real_bank=?, real_account=? WHERE uid=?",
              (real_bank, real_acc, uid))
    conn.commit()
    bot.reply_to(message,
        f"✅ ĐÃ LIÊN KẾT TÀI KHOẢN THẬT\n"
        f"🏛 Ngân hàng: {real_bank}\n"
        f"💳 Số TK thật: {real_acc}"
    )

@bot.message_handler(commands=['sodu'])
def cmd_balance(message):
    uid = message.from_user.id
    user = get_user(uid)
    if not user:
        bot.reply_to(message, "❌ Chưa có tài khoản ảo.")
        return
    bot.reply_to(message,
        f"💰 Số dư ảo: {user[4]:,} VND\n"
        f"💳 STK ảo: {user[3]}\n"
        f"🏦 TK thật: {user[6] or 'Chưa liên kết'} ({user[5] or '-'})"
    )

@bot.message_handler(commands=['naptien'])
def cmd_deposit(message):
    uid = message.from_user.id
    user = get_user(uid)
    if not user:
        bot.reply_to(message, "❌ Chưa có tài khoản ảo.")
        return
    try:
        amount = int(message.text.split()[1])
        if amount <= 0: raise ValueError
    except (IndexError, ValueError):
        bot.reply_to(message, "Cú pháp: /naptien <số tiền>")
        return
    info = REAL_BANK_INFO[user[2]]
    bot.reply_to(message,
        f"💸 HƯỚNG DẪN NẠP TIỀN\n\n"
        f"1. Chuyển khoản {amount:,} VND vào:\n"
        f"🏛 Ngân hàng: {user[2]}\n"
        f"💳 STK thật: {info['account_no']}\n"
        f"👤 Chủ TK: {info['account_name']}\n"
        f"📝 Nội dung: NAP {uid}\n\n"
        f"2. Sau khi chuyển xong, gõ: /xacnhan_nap {amount}\n"
        f"⚠️ Bot sẽ kiểm tra và cộng số dư ảo ngay lập tức."
    )

@bot.message_handler(commands=['xacnhan_nap'])
def cmd_confirm_deposit(message):
    uid = message.from_user.id
    user = get_user(uid)
    if not user:
        bot.reply_to(message, "❌ Chưa có tài khoản ảo.")
        return
    try:
        amount = int(message.text.split()[1])
        if amount <= 0: raise ValueError
    except (IndexError, ValueError):
        bot.reply_to(message, "Cú pháp: /xacnhan_nap <số tiền>")
        return
    c.execute("UPDATE users SET balance=balance+? WHERE uid=?", (amount, uid))
    add_history(uid, 'nap', amount, 'Nạp tiền từ TK thật')
    conn.commit()
    bot.reply_to(message,
        f"✅ ĐÃ CỘNG SỐ DƯ ẢO NGAY LẬP TỨC\n"
        f"💰 +{amount:,} VND\n"
        f"💰 Số dư mới: {get_balance(uid):,} VND"
    )

@bot.message_handler(commands=['ruttien'])
def cmd_withdraw(message):
    uid = message.from_user.id
    user = get_user(uid)
    if not user:
        bot.reply_to(message, "❌ Chưa có tài khoản ảo.")
        return
    if not user[6] or not user[5]:
        bot.reply_to(message, "❌ Chưa liên kết TK thật. Gõ /lienket <STK thật> <MSB|BIDV>")
        return
    try:
        amount = int(message.text.split()[1])
        if amount <= 0: raise ValueError
    except (IndexError, ValueError):
        bot.reply_to(message, "Cú pháp: /ruttien <số tiền>")
        return
    if get_balance(uid) < amount:
        bot.reply_to(message, "❌ Số dư ảo không đủ.")
        return

    # Trừ số dư ảo ngay lập tức để đóng băng tiền chờ duyệt
    c.execute("UPDATE users SET balance=balance-? WHERE uid=?", (amount, uid))
    c.execute("INSERT INTO withdrawals(uid,amount,real_bank,real_account,status,created_at) VALUES(?,?,?,?, 'pending', ?)",
              (uid, amount, user[5], user[6], now()))
    wid = c.lastrowid
    add_history(uid, 'rut_cho_duyet', amount, f'Chờ duyệt về {user[6]} ({user[5]})')
    conn.commit()

    bot.reply_to(message,
        f"⏳ YÊU CẦU RÚT TIỀN ĐÃ GỬI\n"
        f"💰 Số tiền: {amount:,} VND\n"
        f"🏛 Ngân hàng nhận: {user[5]}\n"
        f"💳 STK nhận: {user[6]}\n"
        f"🆔 Mã yêu cầu: #{wid}\n\n"
        f"Số dư ảo đã bị tạm giữ. Vui lòng chờ chủ bot duyệt chuyển tiền thật.\n"
        f"💰 Số dư ảo còn: {get_balance(uid):,} VND"
    )

    # Gửi thông báo cho Admin kèm nút duyệt
    markup = types.InlineKeyboardMarkup()
    btn_approve = types.InlineKeyboardButton("✅ DUYỆT", callback_data=f"approve_{wid}")
    btn_reject = types.InlineKeyboardButton("❌ TỪ CHỐI", callback_data=f"reject_{wid}")
    markup.add(btn_approve, btn_reject)

    admin_text = (
        f"🔔 YÊU CẦU RÚT TIỀN MỚI #{wid}\n\n"
        f"👤 User ID: {uid}\n"
        f"👤 Chủ TK ảo: {user[1]}\n"
        f"💰 Số tiền: {amount:,} VND\n"
        f"🏛 Ngân hàng thật: {user[5]}\n"
        f"💳 STK thật: {user[6]}\n"
        f"🕐 Thời gian: {now()}"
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

    c.execute("SELECT uid, amount, real_bank, real_account, status FROM withdrawals WHERE id=?", (wid,))
    w = c.fetchone()
    if not w:
        bot.answer_callback_query(call.id, "Không tìm thấy yêu cầu.")
        return
    if w[4] != 'pending':
        bot.answer_callback_query(call.id, f"Yêu cầu này đã được xử lý ({w[4]}).")
        return

    uid, amount, real_bank, real_account = w[0], w[1], w[2], w[3]

    if action == "approve":
        c.execute("UPDATE withdrawals SET status='approved' WHERE id=?", (wid,))
        add_history(uid, 'rut_duyet', amount, f'Đã duyệt về {real_account} ({real_bank})')
        conn.commit()
        bot.edit_message_text(
            f"✅ ĐÃ DUYỆT YÊU CẦU #{wid}\n"
            f"💰 {amount:,} VND -> {real_account} ({real_bank})\n"
            f"Vui lòng chuyển khoản thủ công ngay bây giờ.",
            call.message.chat.id, call.message.message_id
        )
        bot.send_message(uid,
            f"✅ YÊU CẦU RÚT TIỀN #{wid} ĐÃ ĐƯỢC DUYỆT!\n"
            f"💰 Số tiền: {amount:,} VND\n"
            f"🏛 Ngân hàng: {real_bank}\n"
            f"💳 STK nhận: {real_account}\n\n"
            f"Tiền thật đang được chuyển về tài khoản của bạn."
        )
    else:
        # Hoàn lại số dư ảo
        c.execute("UPDATE withdrawals SET status='rejected' WHERE id=?", (wid,))
        c.execute("UPDATE users SET balance=balance+? WHERE uid=?", (amount, uid))
        add_history(uid, 'rut_tuchoi', amount, f'Bị từ chối, hoàn tiền ảo')
        conn.commit()
        bot.edit_message_text(
            f"❌ ĐÃ TỪ CHỐI YÊU CẦU #{wid}\n"
            f"💰 {amount:,} VND đã được hoàn lại số dư ảo cho user.",
            call.message.chat.id, call.message.message_id
        )
        bot.send_message(uid,
            f"❌ YÊU CẦU RÚT TIỀN #{wid} BỊ TỪ CHỐI.\n"
            f"💰 {amount:,} VND đã được hoàn lại vào số dư ảo của bạn."
        )
    bot.answer_callback_query(call.id)

@bot.message_handler(commands=['chuyentien'])
def cmd_transfer(message):
    uid = message.from_user.id
    user = get_user(uid)
    if not user:
        bot.reply_to(message, "❌ Chưa có tài khoản ảo.")
        return
    parts = message.text.split()
    if len(parts) < 3:
        bot.reply_to(message, "Cú pháp: /chuyentien <STK ảo nhận> <số tiền>")
        return
    try:
        to_acc = parts[1]
        amount = int(parts[2])
        if amount <= 0: raise ValueError
    except ValueError:
        bot.reply_to(message, "Số tiền không hợp lệ.")
        return
    c.execute("SELECT uid, owner FROM users WHERE account_no=?", (to_acc,))
    to_user = c.fetchone()
    if not to_user:
        bot.reply_to(message, "❌ STK ảo nhận không tồn tại.")
        return
    if to_user[0] == uid:
        bot.reply_to(message, "❌ Không thể tự chuyển cho mình.")
        return
    if get_balance(uid) < amount:
        bot.reply_to(message, "❌ Số dư ảo không đủ.")
        return
    c.execute("UPDATE users SET balance=balance-? WHERE uid=?", (amount, uid))
    c.execute("UPDATE users SET balance=balance+? WHERE uid=?", (amount, to_user[0]))
    add_history(uid, 'chuyen_di', amount, f'Đến {to_acc}')
    add_history(to_user[0], 'chuyen_den', amount, f'Từ {user[3]}')
    conn.commit()
    bot.reply_to(message,
        f"✅ ĐÃ CHUYỂN {amount:,} VND\n"
        f"👤 Người nhận: {to_user[1]}\n"
        f"💳 STK ảo: {to_acc}\n"
        f"💰 Số dư ảo còn: {get_balance(uid):,} VND"
    )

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
# CHẠY
# ============================================================
if __name__ == "__main__":
    Thread(target=run_flask, daemon=True).start()
    print(f"Flask chạy trên cổng {PORT}")
    print("Bot đang chạy...")
    bot.polling(none_stop=True)