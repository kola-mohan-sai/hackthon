"""AI-Powered Blockchain-Based Smart Lending Platform (hackathon prototype).

Run:  python3 ml/train_model.py   (once, trains the ML model)
      python3 app.py              (serves http://localhost:8000)

Five mandatory components:
1. Digital identity  - register/login, roles, HMAC-signed identity proof
2. Blockchain        - hash-linked append-only ledger + tamper detection
3. Smart contract    - LoanContract simulation (Solidity source in contracts/)
4. AI/ML             - trained softmax model in ml/model.json, with explanation
5. Decentralized doc - content-addressed storage (CID = hash of content),
                       IPFS-equivalent test setup; swap in Pinata for real IPFS
All data is synthetic. No real money, identity or banking is involved.
"""
import base64, hashlib, hmac, json, math, os, secrets, smtplib, sqlite3, time
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))
SECRET = os.getenv("SECRET_KEY", "hackathon-demo-secret-change-me").encode()
_mp = os.path.join(ROOT, "ml", "model.json")
if not os.path.exists(_mp): _mp = os.path.join(ROOT, "model.json")
MODEL = json.load(open(_mp))
LABELS = ["Low", "Medium", "High"]

# ---------------- state (in-memory demo store) ----------------
users = {}       # email -> {name, role, pass_hash, salt, identity_proof}
sessions = {}    # token -> email
loans = {}       # loan_id -> loan dict
ledger = []      # hash-linked blocks
documents = {}   # cid -> {name, size}
os.makedirs(os.path.join(ROOT, "storage"), exist_ok=True)

# ---- persistent data ----
# If MONGODB_URI is set (MongoDB Atlas free tier), all data lives in MongoDB
# and survives Render restarts/redeploys. Without it, local SQLite (data.db)
# is used so the demo still runs with zero setup.
MONGODB_URI = os.getenv("MONGODB_URI", "").strip()
_mongo_kv = None
if MONGODB_URI:
    from pymongo import MongoClient
    _client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=10000)
    _client.admin.command("ping")  # fail fast on bad URI
    _mongo_kv = _client[os.getenv("MONGODB_DB", "smart_lending")]["kv"]
DATABASE_MODE = "mongodb" if _mongo_kv is not None else "sqlite"
DB = os.path.join(ROOT, "data.db")
def db_init():
    con = sqlite3.connect(DB)
    con.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT)")
    con.commit(); return con
def persist():
    items = [("users", users), ("loans", loans), ("ledger", ledger), ("documents", documents)]
    if _mongo_kv is not None:
        for k, v in items:
            _mongo_kv.replace_one({"_id": k}, {"_id": k, "v": json.dumps(v)}, upsert=True)
        return
    con = db_init()
    for k, v in items:
        con.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (k, json.dumps(v)))
    con.commit(); con.close()
def load_state():
    if _mongo_kv is not None:
        rows = [(d["_id"], d["v"]) for d in _mongo_kv.find({})]
    else:
        con = db_init(); rows = list(con.execute("SELECT k, v FROM kv")); con.close()
    for k, v in rows:
        data = json.loads(v)
        if k == "users": users.update(data)
        elif k == "loans": loans.update(data)
        elif k == "ledger": ledger.extend(data)
        elif k == "documents": documents.update(data)
load_state()

LAST_EMAIL_ERROR = ""

def send_verification_email(email, code):
    """Send OTP through Gmail SMTP using SMTP_USER and SMTP_PASS (App Password)."""
    global LAST_EMAIL_ERROR
    host = (os.getenv("SMTP_HOST") or "smtp.gmail.com").strip()
    user = (os.getenv("SMTP_USER") or "").strip()
    pw = (os.getenv("SMTP_PASS") or "").replace(" ", "").strip()
    if not (user and pw):
        LAST_EMAIL_ERROR = "Gmail OTP is not set up in Render. Add SMTP_USER and SMTP_PASS."
        return False
    msg = EmailMessage()
    msg["Subject"] = "Your Smart Lending OTP"
    msg["From"], msg["To"] = user, email
    msg.set_content(f"Welcome to Smart Lending Platform.\nYour OTP is: {code}\nIt expires in 10 minutes. Do not share it with anyone.")
    try:
        with smtplib.SMTP(host, int(os.getenv("SMTP_PORT", "587")), timeout=20) as smtp:
            smtp.starttls(); smtp.login(user, pw); smtp.send_message(msg)
        LAST_EMAIL_ERROR = ""
        return True
    except Exception as e:
        LAST_EMAIL_ERROR = f"Gmail could not send OTP ({type(e).__name__}). Check SMTP_USER and Gmail App Password in Render."
        print(LAST_EMAIL_ERROR)
        return False

LAST_SMS_ERROR = ""

def twilio_credentials():
    sid = (os.getenv("TWILIO_ACCOUNT_SID") or "").strip().strip('"').strip("'")
    tok = (os.getenv("TWILIO_AUTH_TOKEN") or "").strip().strip('"').strip("'")
    return sid, tok

def twilio_post(url, fields):
    global LAST_SMS_ERROR
    import urllib.request, urllib.parse, urllib.error, base64
    sid, tok = twilio_credentials()
    if not (sid and tok):
        LAST_SMS_ERROR = "Twilio Account SID/Auth Token missing in Render"
        return None
    req = urllib.request.Request(url, data=urllib.parse.urlencode(fields).encode())
    req.add_header("Authorization", "Basic " + base64.b64encode(f"{sid}:{tok}".encode()).decode())
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            LAST_SMS_ERROR = ""
            return json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode())
            LAST_SMS_ERROR = f"Twilio error {detail.get('code', e.code)}: {detail.get('message', 'request rejected')}"
        except Exception:
            LAST_SMS_ERROR = f"Twilio HTTP error {e.code}"
        print(LAST_SMS_ERROR)
        return None
    except Exception as e:
        LAST_SMS_ERROR = f"SMS connection error: {type(e).__name__}"
        print(LAST_SMS_ERROR)
        return None

def verify_service_sid():
    return (os.getenv("TWILIO_VERIFY_SERVICE_SID") or "").strip().strip('"').strip("'")

def start_twilio_verify(phone):
    service = verify_service_sid()
    to = phone if phone.startswith("+") else "+91" + phone.lstrip("0")
    result = twilio_post(f"https://verify.twilio.com/v2/Services/{service}/Verifications",
                         {"To": to, "Channel": "sms"})
    return bool(result and result.get("status") in ("pending", "approved"))

def check_twilio_verify(phone, code):
    service = verify_service_sid()
    to = phone if phone.startswith("+") else "+91" + phone.lstrip("0")
    result = twilio_post(f"https://verify.twilio.com/v2/Services/{service}/VerificationCheck",
                         {"To": to, "Code": str(code)})
    return bool(result and result.get("status") == "approved")

def otp_is_valid(user, code):
    if verify_service_sid():
        return check_twilio_verify(user.get("phone", ""), code)
    return sha(str(code)) == user.get("otp_hash")

def send_otp_sms(phone, code):
    """Real SMS via Twilio if TWILIO_ACCOUNT_SID/AUTH_TOKEN/FROM_NUMBER env vars set."""
    global LAST_SMS_ERROR
    if verify_service_sid():
        return start_twilio_verify(phone)
    sid = (os.getenv("TWILIO_ACCOUNT_SID") or "").strip().strip('"').strip("'")
    tok = (os.getenv("TWILIO_AUTH_TOKEN") or "").strip().strip('"').strip("'")
    frm = (os.getenv("TWILIO_FROM_NUMBER") or "").strip().strip('"').strip("'").replace(" ", "")
    if not (sid and tok and frm and phone):
        LAST_SMS_ERROR = "Twilio variables missing in Render"
        return False
    import urllib.request, urllib.parse, urllib.error, base64
    to = phone if phone.startswith("+") else "+91" + phone.lstrip("0")
    data = urllib.parse.urlencode({"To": to, "From": frm,
        "Body": f"Your Smart Lending OTP is {code}. It expires in 10 minutes."}).encode()
    req = urllib.request.Request(
        f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json", data=data)
    req.add_header("Authorization", "Basic " + base64.b64encode(f"{sid}:{tok}".encode()).decode())
    try:
        urllib.request.urlopen(req, timeout=15)
        LAST_SMS_ERROR = ""
        return True
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode())
            LAST_SMS_ERROR = f"Twilio error {detail.get('code', e.code)}: {detail.get('message', 'SMS rejected')}"
        except Exception:
            LAST_SMS_ERROR = f"Twilio HTTP error {e.code}"
        print(LAST_SMS_ERROR)
        return False
    except Exception as e:
        LAST_SMS_ERROR = f"SMS connection error: {type(e).__name__}"
        print(LAST_SMS_ERROR)
        return False

def sha(s): return hashlib.sha256(s.encode()).hexdigest()

def clean_phone(phone):
    digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
    return digits[-10:] if len(digits) >= 10 else digits

def find_user_by_phone(phone, role=None):
    wanted = clean_phone(phone)
    matches = [u for u in users.values() if clean_phone(u.get("phone", "")) == wanted and wanted]
    if role:
        matches = [u for u in matches if u.get("role") == role]
    return matches[-1] if matches else None

# ---------------- 1. Digital identity ----------------
def make_identity(email, name, role):
    payload = f"{email}|{name}|{role}|{int(time.time())}"
    sig = hmac.new(SECRET, payload.encode(), hashlib.sha256).hexdigest()
    return {"did": "did:smartlending:" + sha(email)[:16], "payload": payload, "signature": sig}

def verify_identity(proof):
    expect = hmac.new(SECRET, proof["payload"].encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expect, proof["signature"])

# ---------------- 2. Blockchain ledger ----------------
def add_block(event, data):
    prev = ledger[-1]["hash"] if ledger else "GENESIS"
    block = {"index": len(ledger), "time": int(time.time()), "event": event,
             "data": data, "prev_hash": prev}
    block["hash"] = sha(json.dumps(block, sort_keys=True))
    ledger.append(block)
    persist()
    return block

def verify_ledger(blocks=None):
    blocks = ledger if blocks is None else blocks
    prev = "GENESIS"
    for block in blocks:
        body = {k: block[k] for k in ("index", "time", "event", "data", "prev_hash")}
        if block["prev_hash"] != prev or block["hash"] != sha(json.dumps(body, sort_keys=True)):
            return {"valid": False, "broken_at_block": block["index"]}
        prev = block["hash"]
    return {"valid": True, "blocks": len(blocks)}

# ---------------- 4. AI/ML risk model ----------------
def assess_risk(f):
    raw = [f["monthly_income"], f["loan_amount"], f["tenure_months"],
           f["employment_years"], f["past_repayments_missed"], f["existing_debt_ratio"]]
    x = [min(1, max(0, (v - lo) / (hi - lo)))
         for v, (lo, hi) in zip(raw, MODEL["ranges"])]
    W, b = MODEL["weights"], MODEL["bias"]
    logits = [sum(W[c][i] * x[i] for i in range(len(x))) + b[c] for c in range(3)]
    m = max(logits); exps = [math.exp(v - m) for v in logits]; s = sum(exps)
    probs = [e / s for e in exps]
    cls = max(range(3), key=lambda c: probs[c])
    # explanation: features pushing most towards the predicted class
    contrib = sorted(((W[cls][i] * x[i], MODEL["features"][i]) for i in range(len(x))),
                     reverse=True)
    reasons = []
    nice = {"monthly_income": "monthly income level", "loan_amount": "requested loan amount",
            "tenure_months": "loan tenure", "employment_years": "employment stability",
            "past_repayments_missed": "past missed repayments",
            "existing_debt_ratio": "existing debt burden"}
    for val, name in contrib[:3]:
        reasons.append(f"{nice[name]} ({'increases' if val > 0 else 'reduces'} risk)")
    emi = f["loan_amount"] / max(1, f["tenure_months"])
    if emi / max(1, f["monthly_income"]) > 0.4:
        reasons.append("monthly instalment is high compared with income")
    risk_score = round((probs[1] * 50 + probs[2] * 100))
    return {"risk_category": LABELS[cls], "risk_score": risk_score,
            "probabilities": {LABELS[i]: round(probs[i], 3) for i in range(3)},
            "explanation": reasons, "model_accuracy": MODEL["test_accuracy"]}

# ---------------- 3. Smart contract simulation ----------------
class LoanContract:
    """Mirrors contracts/LoanContract.sol rules."""
    def __init__(self, loan):
        self.loan = loan
    def approve(self, by_role):
        if by_role not in ("lender", "admin"): return False, "Only lender/admin can approve"
        if self.loan["status"] != "PENDING": return False, "Loan is not pending"
        self.loan["status"] = "APPROVED"; return True, "Approved by smart contract"
    def disburse(self):
        if self.loan["status"] != "APPROVED":
            return False, "Disbursement blocked: loan not approved"
        self.loan["status"] = "DISBURSED"
        self.loan["outstanding"] = self.loan["amount"]
        return True, f"Simulated disbursement of {self.loan['amount']} test tokens"
    def repay(self, amount):
        if self.loan["status"] not in ("DISBURSED", "REPAYING"):
            return False, "Repayment blocked: loan not disbursed"
        if amount <= 0: return False, "Repayment blocked: amount must be positive"
        if amount > self.loan["outstanding"]:
            return False, "Repayment blocked: amount exceeds outstanding balance"
        self.loan["outstanding"] -= amount
        self.loan["status"] = "CLOSED" if self.loan["outstanding"] == 0 else "REPAYING"
        return True, f"Repayment accepted, outstanding {self.loan['outstanding']}"

# ---------------- 5. Decentralized document storage ----------------
def store_document(name, content_bytes):
    cid = "bafy" + hashlib.sha256(content_bytes).hexdigest()[:44]  # content address
    with open(os.path.join(ROOT, "storage", cid), "wb") as fh:
        fh.write(content_bytes)
    documents[cid] = {"name": name, "size": len(content_bytes),
                      "content_base64": base64.b64encode(content_bytes).decode()}
    return cid

def fetch_document(cid):
    if cid not in documents: return None
    if documents[cid].get("content_base64"):
        data = base64.b64decode(documents[cid]["content_base64"])
    else:
        path = os.path.join(ROOT, "storage", cid)
        if not os.path.exists(path): return None
        data = open(path, "rb").read()
    # integrity: content must still hash to its CID
    assert "bafy" + hashlib.sha256(data).hexdigest()[:44] == cid
    return data

# ---------------- HTTP API ----------------
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)
    def body(self):
        return json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
    def current_user(self):
        token = self.headers.get("Authorization", "").replace("Bearer ", "")
        email = sessions.get(token)
        return users.get(email) if email else None

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            _ip = os.path.join(ROOT, "static", "index.html")
            if not os.path.exists(_ip): _ip = os.path.join(ROOT, "index.html")
            data = open(_ip, "rb").read()
            self.send_response(200); self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(data))); self.end_headers()
            self.wfile.write(data); return
        if path == "/api/health":
            return self.send_json({"ok": True, "database": DATABASE_MODE,
                "email_configured": bool(os.getenv("SMTP_USER") and os.getenv("SMTP_PASS")), "twilio_configured": bool(os.getenv("TWILIO_ACCOUNT_SID") and os.getenv("TWILIO_AUTH_TOKEN") and os.getenv("TWILIO_FROM_NUMBER")),
                "twilio_sid_format_ok": (os.getenv("TWILIO_ACCOUNT_SID") or "").strip().startswith("AC"),
                "twilio_from_format_ok": (os.getenv("TWILIO_FROM_NUMBER") or "").strip().replace(" ", "").startswith("+"),
                "twilio_verify_configured": bool((os.getenv("TWILIO_VERIFY_SERVICE_SID") or "").strip()),
                "users": len(users), "loans": len(loans), "ledger_blocks": len(ledger)})
        if path == "/api/ledger":
            return self.send_json({"blocks": ledger, "verification": verify_ledger()})
        if path == "/api/loans":
            user = self.current_user()
            if not user: return self.send_json({"error": "login required"}, 401)
            visible = [l for l in loans.values()
                       if user["role"] in ("lender", "admin", "auditor") or l["borrower"] == user["email"]]
            return self.send_json({"loans": visible, "role": user["role"], "name": user["name"]})
        if path.startswith("/api/loans/") and path.endswith("/timeline"):
            user = self.current_user()
            if not user: return self.send_json({"error": "login required"}, 401)
            loan_id = path.split("/")[3]
            loan = loans.get(loan_id)
            if not loan: return self.send_json({"error": "loan not found"}, 404)
            if user["role"] == "borrower" and loan["borrower"] != user["email"]:
                return self.send_json({"error": "not your loan"}, 403)
            events = [{"index": b["index"], "time": b["time"], "event": b["event"],
                       "data": b["data"], "hash": b["hash"], "prev_hash": b["prev_hash"]}
                      for b in ledger if isinstance(b.get("data"), dict) and b["data"].get("loan") == loan_id]
            return self.send_json({"loan": loan, "events": events, "verification": verify_ledger()})
        if path.startswith("/api/document/"):
            cid = path.split("/")[-1]; data = fetch_document(cid)
            if data is None: return self.send_json({"error": "document not found"}, 404)
            return self.send_json({"cid": cid, "name": documents[cid]["name"],
                                   "content_base64": base64.b64encode(data).decode()})
        return self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        path = urlparse(self.path).path
        d = self.body()
        if path == "/api/register":
            if not d["email"].lower().endswith("@gmail.com"):
                return self.send_json({"error": "Please register with a Gmail address only"}, 400)
            if d["email"] in users: return self.send_json({"error": "already registered"}, 400)
            salt = secrets.token_hex(8)
            d.setdefault("role", "borrower")
            if not d.get("name") or not d.get("password"):
                return self.send_json({"error": "Name and password are mandatory"}, 400)
            if len(clean_phone(d.get("phone", ""))) != 10:
                return self.send_json({"error": "Enter a valid 10-digit phone number"}, 400)
            d["phone"] = clean_phone(d.get("phone", ""))
            proof = make_identity(d["email"], d["name"], d["role"])
            code = f"{secrets.randbelow(900000)+100000}"
            users[d["email"]] = {"email": d["email"], "name": d["name"], "role": d["role"],
                                 "salt": salt, "pass_hash": sha(salt + d["password"]),
                                 "phone": d.get("phone",""), "identity_proof": proof, "verified": False,
                                 "otp_hash": sha(code), "otp_expiry": int(time.time()) + 600}
            email_sent = send_verification_email(d["email"], code)
            persist()
            if not email_sent:
                return self.send_json({"error": "Account created, but Gmail OTP could not be sent. " + LAST_EMAIL_ERROR, "email_sent": False}, 502)
            return self.send_json({"message": f"OTP sent to your Gmail {d['email']}",
                                   "email_sent": True, "identity_proof": proof})
        if path == "/api/verify-email":
            u = users.get(d["email"])
            if not u: return self.send_json({"error": "email not registered"}, 404)
            if int(time.time()) > u.get("otp_expiry", 0):
                return self.send_json({"error": "code expired, register again"}, 400)
            if not otp_is_valid(u, d["code"]):
                return self.send_json({"error": "wrong verification code"}, 400)
            u["verified"] = True; persist()
            add_block("EMAIL_VERIFIED", {"did": u["identity_proof"]["did"], "role": u["role"]})
            token = secrets.token_hex(16); sessions[token] = u["email"]
            return self.send_json({"message": "OTP verified. You are logged in.", "token": token,
                                   "name": u["name"], "role": u["role"],
                                   "identity_proof": u["identity_proof"]})
        if path == "/api/forgot-password":
            u = users.get(d["email"])
            if not u: return self.send_json({"error": "email not registered"}, 404)
            code = f"{secrets.randbelow(900000)+100000}"
            u["otp_hash"] = sha(code); u["otp_expiry"] = int(time.time()) + 600; persist()
            emailed = send_verification_email(d["email"], code)
            resp = {"message": "Reset code sent to your email" if emailed else "Reset code sent", "email_sent": emailed}
            return self.send_json(resp)
        if path == "/api/reset-password":
            u = users.get(d["email"])
            if not u: return self.send_json({"error": "email not registered"}, 404)
            if int(time.time()) > u.get("otp_expiry", 0):
                return self.send_json({"error": "code expired, click Forgot Password again"}, 400)
            if not otp_is_valid(u, d["code"]):
                return self.send_json({"error": "wrong reset code"}, 400)
            u["salt"] = secrets.token_hex(8)
            u["pass_hash"] = sha(u["salt"] + d["new_password"]); u["verified"] = True; persist()
            return self.send_json({"message": "Password changed. Now login with new password."})
        if path == "/api/gmail-login-otp":
            email = str(d.get("email", "")).strip().lower()
            if not email.endswith("@gmail.com"):
                return self.send_json({"error": "Please enter a Gmail address."}, 400)
            u = users.get(email)
            if not u or (d.get("role") and u.get("role") != d.get("role")):
                return self.send_json({"error": "This Gmail is not registered for the selected role. Please register first."}, 404)
            code = f"{secrets.randbelow(900000)+100000}"
            u["otp_hash"] = sha(code); u["otp_expiry"] = int(time.time()) + 600; persist()
            if not send_verification_email(email, code):
                return self.send_json({"error": LAST_EMAIL_ERROR, "email_sent": False}, 502)
            return self.send_json({"message": f"OTP sent to your Gmail {email}", "email_sent": True,
                                   "name": u["name"], "role": u["role"]})
        if path == "/api/gmail-login-verify":
            email = str(d.get("email", "")).strip().lower()
            u = users.get(email)
            if not u or (d.get("role") and u.get("role") != d.get("role")):
                return self.send_json({"error": "This Gmail is not registered for the selected role."}, 404)
            if int(time.time()) > u.get("otp_expiry", 0):
                return self.send_json({"error": "OTP expired. Tap Send OTP again."}, 400)
            if sha(str(d.get("code", ""))) != u.get("otp_hash"):
                return self.send_json({"error": "Wrong OTP. Please check your Gmail and try again."}, 400)
            u["verified"] = True; u.pop("otp_hash", None); u.pop("otp_expiry", None); persist()
            add_block("GMAIL_OTP_LOGIN", {"did": u["identity_proof"]["did"], "role": u["role"]})
            token = secrets.token_hex(16); sessions[token] = u["email"]
            return self.send_json({"message": f"Welcome, {u['name']}. You are logged in.", "token": token,
                                   "name": u["name"], "role": u["role"],
                                   "identity_proof": u["identity_proof"]})
        if path == "/api/phone-login-otp":
            phone = clean_phone(d.get("phone", ""))
            if len(phone) != 10:
                return self.send_json({"error": "Enter a valid 10-digit phone number"}, 400)
            u = find_user_by_phone(phone, d.get("role"))
            if not u:
                return self.send_json({"error": "This phone number is not registered for the selected role. Please register first."}, 404)
            code = f"{secrets.randbelow(900000)+100000}"
            u["otp_hash"] = sha(code); u["otp_expiry"] = int(time.time()) + 600; persist()
            if not send_otp_sms(phone, code):
                return self.send_json({"error": "OTP SMS could not be sent. " + LAST_SMS_ERROR, "sms_sent": False}, 502)
            return self.send_json({"message": f"OTP sent by SMS to {phone}", "sms_sent": True,
                                   "name": u["name"], "role": u["role"]})
        if path == "/api/phone-login-verify":
            phone = clean_phone(d.get("phone", ""))
            u = find_user_by_phone(phone, d.get("role"))
            if not u:
                return self.send_json({"error": "This phone number is not registered for the selected role."}, 404)
            if int(time.time()) > u.get("otp_expiry", 0):
                return self.send_json({"error": "OTP expired. Tap Send OTP again."}, 400)
            if not otp_is_valid(u, d.get("code", "")):
                return self.send_json({"error": "Wrong OTP. Please check and try again."}, 400)
            u["verified"] = True; u.pop("otp_hash", None); u.pop("otp_expiry", None); persist()
            add_block("PHONE_OTP_LOGIN", {"did": u["identity_proof"]["did"], "role": u["role"]})
            token = secrets.token_hex(16); sessions[token] = u["email"]
            return self.send_json({"message": f"Welcome, {u['name']}. You are logged in.", "token": token,
                                   "name": u["name"], "role": u["role"],
                                   "identity_proof": u["identity_proof"]})
        if path == "/api/login-otp":
            u = users.get(d["email"])
            if not u: return self.send_json({"error": "email not registered"}, 404)
            code = f"{secrets.randbelow(900000)+100000}"
            u["otp_hash"] = sha(code); u["otp_expiry"] = int(time.time()) + 600; persist()
            sent = send_otp_sms(u.get("phone",""), code)
            if not sent:
                return self.send_json({"error": "OTP SMS could not be sent. " + LAST_SMS_ERROR, "sms_sent": False}, 502)
            return self.send_json({"message": f"OTP sent by SMS to your phone {u.get('phone','')}", "sms_sent": sent})
        if path == "/api/login":
            u = users.get(d["email"])
            if not u or u["pass_hash"] != sha(u["salt"] + d["password"]):
                return self.send_json({"error": "invalid login"}, 401)
            if not u.get("verified"):
                return self.send_json({"error": "email not verified yet"}, 403)
            token = secrets.token_hex(16); sessions[token] = d["email"]
            return self.send_json({"token": token, "name": u["name"], "role": u["role"],
                                   "identity_proof": u["identity_proof"]})
        user = self.current_user()
        if not user: return self.send_json({"error": "login required"}, 401)

        if path == "/api/admin/stats":
            if user["role"] not in ("admin", "auditor"):
                return self.send_json({"error": "only admin/auditor can view"}, 403)
            return self.send_json({"users": len(users), "loans": len(loans),
                "ledger_blocks": len(ledger), "documents": len(documents),
                "user_list": [{"email": u["email"], "name": u["name"], "role": u["role"],
                               "phone": u.get("phone",""), "verified": u.get("verified", False)}
                              for u in users.values()],
                "loan_statuses": [l["status"] for l in loans.values()]})
        if path == "/api/loans/apply":
            if user["role"] != "borrower":
                return self.send_json({"error": "only borrowers can apply"}, 403)
            risk = assess_risk(d)
            loan_id = "LOAN-" + secrets.token_hex(3).upper()
            loan = {"id": loan_id, "borrower": user["email"], "borrower_name": user["name"],
                    "amount": d["loan_amount"], "monthly_income": d["monthly_income"],
                    "tenure_months": d["tenure_months"], "employment_years": d["employment_years"],
                    "past_repayments_missed": d["past_repayments_missed"],
                    "existing_debt_ratio": d["existing_debt_ratio"],
                    "estimated_emi": round(d["loan_amount"] / max(1, d["tenure_months"])),
                    "age": d.get("age"), "employment_type": d.get("employment_type", "Salaried"),
                    "monthly_expenses": d.get("monthly_expenses", 0), "existing_loan_amount": d.get("existing_loan_amount", 0),
                    "credit_score": d.get("credit_score", 700), "bank_balance": d.get("bank_balance", 0),
                    "loan_purpose": d.get("loan_purpose", "Personal"),
                    "debt_to_income_ratio": round((d.get("monthly_expenses", 0) + d.get("existing_loan_amount", 0) / 12) / max(1, d["monthly_income"]), 2),
                    "disposable_income": max(0, d["monthly_income"] - d.get("monthly_expenses", 0)),
                    "created_at": int(time.time()), "status": "PENDING",
                    "outstanding": 0, "risk": risk, "document_cid": None, "decision_reason": ""}
            loans[loan_id] = loan
            add_block("LOAN_APPLICATION", {"loan": loan_id, "amount": d["loan_amount"]})
            add_block("AI_RISK_RESULT", {"loan": loan_id, "risk": risk["risk_category"],
                                         "probabilities": risk["probabilities"]})
            return self.send_json({"loan": loan})
        if path == "/api/loans/decision":
            loan = loans.get(d["loan_id"])
            if not loan: return self.send_json({"error": "loan not found"}, 404)
            if d["decision"] == "approve":
                ok, msg = LoanContract(loan).approve(user["role"])
            else:
                ok = user["role"] in ("lender", "admin") and loan["status"] == "PENDING"
                msg = "Rejected by lender/admin" if ok else "Rejection blocked: only lender/admin can reject a pending loan"
                if ok: loan["status"] = "REJECTED"
            loan["decision_reason"] = d.get("reason", "")
            add_block("LENDER_DECISION", {"loan": loan["id"], "decision": d["decision"],
                                          "reason": loan["decision_reason"], "ok": ok})
            return self.send_json({"ok": ok, "message": msg, "loan": loan})
        if path == "/api/loans/disburse":
            loan = loans.get(d["loan_id"])
            if not loan: return self.send_json({"error": "loan not found"}, 404)
            if user["role"] not in ("lender", "admin"):
                ok, msg = False, "Disbursement blocked: only lender/admin can disburse"
            else:
                ok, msg = LoanContract(loan).disburse()
            add_block("DISBURSEMENT", {"loan": loan["id"], "ok": ok, "message": msg})
            return self.send_json({"ok": ok, "message": msg, "loan": loan})
        if path == "/api/loans/repay":
            loan = loans.get(d["loan_id"])
            if not loan: return self.send_json({"error": "loan not found"}, 404)
            if user["role"] == "borrower" and loan["borrower"] != user["email"]:
                ok, msg = False, "Repayment blocked: this is not your loan"
            else:
                ok, msg = LoanContract(loan).repay(float(d["amount"]))
            add_block("REPAYMENT", {"loan": loan["id"], "amount": d["amount"],
                                    "ok": ok, "message": msg})
            return self.send_json({"ok": ok, "message": msg, "loan": loan})
        if path == "/api/document/upload":
            content = base64.b64decode(d["content_base64"])
            cid = store_document(d["name"], content)
            if d.get("loan_id") in loans: loans[d["loan_id"]]["document_cid"] = cid
            add_block("DOCUMENT_STORED", {"cid": cid, "name": d["name"],
                                          "loan": d.get("loan_id")})
            return self.send_json({"cid": cid, "name": d["name"], "size": len(content),
                                   "message": "Agreement stored in IPFS-equivalent content-addressed storage",
                                   "loan_id": d.get("loan_id")})
        if path == "/api/ledger/tamper-demo":
            if len(ledger) < 2: return self.send_json({"error": "need 2+ blocks"}, 400)
            import copy
            simulated = copy.deepcopy(ledger)
            simulated[1]["data"] = {"tampered": True}
            result = verify_ledger(simulated)
            return self.send_json({"message": "Tamper simulation: Block 1 was secretly edited in a copy; real ledger is unchanged",
                                   "verification": result, "real_ledger": verify_ledger()})
        return self.send_json({"error": "not found"}, 404)

if __name__ == "__main__":
    # demo accounts so judges can log in immediately
    for email, name, role in [("borrower@demo.com", "Demo Borrower", "borrower"),
                              ("lender@demo.com", "Demo Lender", "lender"), ("admin@demo.com", "Demo Admin", "admin"), ("auditor@demo.com", "Demo Auditor", "auditor")]:
        salt = secrets.token_hex(8)
        users[email] = {"email": email, "name": name, "role": role, "salt": salt,
                        "pass_hash": sha(salt + "demo123"),
                        "identity_proof": make_identity(email, name, role), "verified": True}
    persist()
    if not ledger: add_block("PLATFORM_STARTED", {"note": "Smart Lending demo ledger"})
    print("Smart Lending Platform running at http://localhost:8000")
    print("Demo logins: borrower@demo.com / demo123   lender@demo.com / demo123")
    ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT", "8000"))), Handler).serve_forever()
