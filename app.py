import os, io, json, secrets, sqlite3
from datetime import datetime, timezone
from functools import wraps
from flask import Flask, request, jsonify, session, send_file, render_template
from werkzeug.security import generate_password_hash, check_password_hash
import qrcode

APP_SECRET = os.environ.get("QR_EVENT_SECRET", "change-this-secret-before-deployment")
DB_PATH = os.environ.get("QR_EVENT_DB", "qr_event.db")
COMMISSION_RATE = 0.07

app = Flask(__name__)
app.secret_key = APP_SECRET
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn

def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(
          id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT UNIQUE NOT NULL,
          password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','organizer','agent'))
        );
        CREATE TABLE IF NOT EXISTS events(
          id INTEGER PRIMARY KEY, organizer_id INTEGER NOT NULL REFERENCES users(id),
          name TEXT NOT NULL, venue TEXT NOT NULL, event_date TEXT NOT NULL,
          description TEXT DEFAULT '', created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tickets(
          id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id),
          buyer_name TEXT NOT NULL, buyer_email TEXT DEFAULT '', category TEXT NOT NULL,
          price INTEGER NOT NULL, token TEXT UNIQUE NOT NULL, payment_status TEXT NOT NULL DEFAULT 'pending',
          status TEXT NOT NULL DEFAULT 'valid', created_at TEXT NOT NULL, checked_in_at TEXT
        );
        CREATE TABLE IF NOT EXISTS settlements(
          id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id),
          ticket_id INTEGER NOT NULL REFERENCES tickets(id), gross INTEGER NOT NULL,
          commission INTEGER NOT NULL, organizer_due INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending'
        );
        CREATE TABLE IF NOT EXISTS payment_settings(
          provider TEXT PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0,
          ussd_code TEXT NOT NULL DEFAULT '', merchant_name TEXT NOT NULL DEFAULT '',
          instructions TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS payment_reports(
          id INTEGER PRIMARY KEY, ticket_id INTEGER NOT NULL REFERENCES tickets(id),
          provider TEXT NOT NULL, payer_phone TEXT NOT NULL, transaction_ref TEXT NOT NULL UNIQUE,
          status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL, reviewed_by INTEGER REFERENCES users(id)
        );
        """)
        # Demo accounts are seeded only on first run.
        if c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"] == 0:
            c.execute("INSERT INTO users(name,email,password_hash,role) VALUES(?,?,?,?)",
                      ("Administrateur QR EVENT","admin@qrevent.demo",generate_password_hash("Demo1234!"),"admin"))
            c.execute("INSERT INTO users(name,email,password_hash,role) VALUES(?,?,?,?)",
                      ("Organisateur Démo","organisateur@qrevent.demo",generate_password_hash("Demo1234!"),"organizer"))
            c.execute("INSERT INTO users(name,email,password_hash,role) VALUES(?,?,?,?)",
                      ("Agent Entrée","agent@qrevent.demo",generate_password_hash("Demo1234!"),"agent"))

def current_user():
    if not session.get("uid"): return None
    with db() as c:
        row = c.execute("SELECT id,name,email,role FROM users WHERE id=?", (session["uid"],)).fetchone()
        return dict(row) if row else None

def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user(): return jsonify(error="Connexion requise"), 401
        return fn(*args, **kwargs)
    return wrapper

@app.get("/")
def index():
    return render_template("index.html")

@app.get("/api/me")
def me():
    return jsonify(user=current_user())

@app.post("/api/login")
def login():
    data=request.get_json(force=True)
    with db() as c:
        u=c.execute("SELECT * FROM users WHERE email=?", (data.get("email","").lower().strip(),)).fetchone()
    if not u or not check_password_hash(u["password_hash"], data.get("password","")):
        return jsonify(error="Identifiants incorrects"), 401
    session["uid"]=u["id"]
    return jsonify(user={"id":u["id"],"name":u["name"],"email":u["email"],"role":u["role"]})

@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)

@app.post("/api/events")
@login_required
def create_event():
    u=current_user()
    if u["role"] not in ("organizer","admin"): return jsonify(error="Accès réservé aux organisateurs"),403
    d=request.get_json(force=True)
    required=("name","venue","event_date")
    if any(not str(d.get(k,"")).strip() for k in required): return jsonify(error="Nom, lieu et date obligatoires"),400
    with db() as c:
        cur=c.execute("INSERT INTO events(organizer_id,name,venue,event_date,description,created_at) VALUES(?,?,?,?,?,?)",
          (u["id"],d["name"].strip(),d["venue"].strip(),d["event_date"],d.get("description",""),datetime.now(timezone.utc).isoformat()))
        eid=cur.lastrowid
    return jsonify(id=eid),201

@app.get("/api/events")
@login_required
def list_events():
    u=current_user()
    with db() as c:
        if u["role"]=="admin":
            rows=c.execute("""SELECT e.*,u.name organizer FROM events e JOIN users u ON u.id=e.organizer_id ORDER BY e.id DESC""").fetchall()
        else:
            rows=c.execute("SELECT * FROM events WHERE organizer_id=? ORDER BY id DESC",(u["id"],)).fetchall()
        result=[]
        for r in rows:
            stats=c.execute("""SELECT COUNT(*) total, SUM(payment_status='paid') paid,
              SUM(status='used') checked, COALESCE(SUM(CASE WHEN payment_status='paid' THEN price ELSE 0 END),0) gross
              FROM tickets WHERE event_id=?""",(r["id"],)).fetchone()
            result.append({**dict(r),"stats":dict(stats)})
    return jsonify(events=result)

@app.post("/api/tickets")
@login_required
def create_ticket():
    u=current_user()
    if u["role"] not in ("organizer","admin"): return jsonify(error="Accès réservé"),403
    d=request.get_json(force=True)
    try: price=int(d.get("price",0))
    except: price=0
    if price<0: return jsonify(error="Prix invalide"),400
    with db() as c:
        event=c.execute("SELECT * FROM events WHERE id=?",(d.get("event_id"),)).fetchone()
        if not event or (u["role"]!="admin" and event["organizer_id"]!=u["id"]):
            return jsonify(error="Événement introuvable"),404
        token=secrets.token_urlsafe(24)
        cur=c.execute("""INSERT INTO tickets(event_id,buyer_name,buyer_email,category,price,token,payment_status,created_at)
          VALUES(?,?,?,?,?,?,?,?)""",(event["id"],d.get("buyer_name","").strip(),d.get("buyer_email","").strip(),
          d.get("category","Standard"),price,token,"pending",datetime.now(timezone.utc).isoformat()))
        tid=cur.lastrowid
    return jsonify(id=tid,token=token,payment_status="pending",
      note="Billet créé en attente de paiement. Ne pas autoriser l'entrée avant confirmation du paiement."),201

@app.post("/api/demo-pay/<int:ticket_id>")
def demo_pay_disabled(ticket_id):
    return jsonify(error="Paiement simulé désactivé dans cette version. Utilisez une confirmation opérateur vérifiée."),410

@app.get("/api/tickets")
@login_required
def tickets():
    u=current_user()
    with db() as c:
        q="""SELECT t.*,e.name event_name,e.event_date,e.venue FROM tickets t JOIN events e ON e.id=t.event_id"""
        if u["role"]!="admin": q+=" WHERE e.organizer_id=?"
        q+=" ORDER BY t.id DESC"
        rows=c.execute(q,() if u["role"]=="admin" else (u["id"],)).fetchall()
    return jsonify(tickets=[dict(r) for r in rows])

@app.get("/api/qr/<token>.png")
@login_required
def qr_png(token):
    with db() as c: t=c.execute("SELECT id FROM tickets WHERE token=?",(token,)).fetchone()
    if not t: return jsonify(error="Billet introuvable"),404
    img=qrcode.make(token)
    out=io.BytesIO(); img.save(out,format="PNG"); out.seek(0)
    return send_file(out,mimetype="image/png")

@app.post("/api/scan")
@login_required
def scan():
    u=current_user()
    if u["role"] not in ("agent","admin","organizer"): return jsonify(error="Accès refusé"),403
    token=request.get_json(force=True).get("token","").strip()
    with db() as c:
        t=c.execute("""SELECT t.*,e.name event_name,e.venue,e.event_date FROM tickets t
          JOIN events e ON e.id=t.event_id WHERE t.token=?""",(token,)).fetchone()
        if not t: return jsonify(result="invalid",message="BILLET INCONNU — accès refusé"),404
        if t["payment_status"]!="paid": return jsonify(result="unpaid",message="PAIEMENT NON CONFIRMÉ — accès refusé",buyer=t["buyer_name"])
        if t["status"]=="used": return jsonify(result="used",message="BILLET DÉJÀ UTILISÉ — accès refusé",buyer=t["buyer_name"])
        c.execute("UPDATE tickets SET status='used',checked_in_at=? WHERE id=?",(datetime.now(timezone.utc).isoformat(),t["id"]))
    return jsonify(result="valid",message="BILLET VALIDE — ACCÈS AUTORISÉ",buyer=t["buyer_name"],
                   event=t["event_name"],category=t["category"],venue=t["venue"])

@app.get("/api/finance")
@login_required
def finance():
    u=current_user()
    with db() as c:
        where="" if u["role"]=="admin" else " WHERE e.organizer_id=?"
        args=() if u["role"]=="admin" else (u["id"],)
        r=c.execute("""SELECT COALESCE(SUM(s.gross),0) gross,COALESCE(SUM(s.commission),0) commission,
          COALESCE(SUM(s.organizer_due),0) organizer_due,COUNT(*) sales
          FROM settlements s JOIN events e ON e.id=s.event_id"""+where,args).fetchone()
    return jsonify(dict(r),commission_rate=COMMISSION_RATE)


@app.get("/api/payment-methods")
def payment_methods():
    with db() as c:
        rows=c.execute("SELECT provider,enabled,ussd_code,merchant_name,instructions FROM payment_settings").fetchall()
    return jsonify(methods=[dict(r) for r in rows if r["enabled"]])

@app.post("/api/admin/payment-settings")
@login_required
def save_payment_settings():
    u=current_user()
    if u["role"]!="admin": return jsonify(error="Accès administrateur requis"),403
    data=request.get_json(force=True)
    provider=data.get("provider")
    if provider not in ("Airtel Money","Moov Money"): return jsonify(error="Opérateur non reconnu"),400
    code=str(data.get("ussd_code","")).strip()
    merchant=str(data.get("merchant_name","")).strip()
    instructions=str(data.get("instructions","")).strip()
    enabled=1 if data.get("enabled") else 0
    if enabled and (not code or not merchant or not instructions):
        return jsonify(error="Code USSD, nom marchand et instructions obligatoires pour activer"),400
    with db() as c:
        c.execute("""INSERT INTO payment_settings(provider,enabled,ussd_code,merchant_name,instructions,updated_at)
          VALUES(?,?,?,?,?,?) ON CONFLICT(provider) DO UPDATE SET enabled=excluded.enabled,
          ussd_code=excluded.ussd_code,merchant_name=excluded.merchant_name,
          instructions=excluded.instructions,updated_at=excluded.updated_at""",
          (provider,enabled,code,merchant,instructions,datetime.now(timezone.utc).isoformat()))
    return jsonify(ok=True,message="Configuration enregistrée")

@app.post("/api/payment-report")
def payment_report():
    data=request.get_json(force=True)
    try: ticket_id=int(data.get("ticket_id"))
    except: return jsonify(error="Billet invalide"),400
    provider=str(data.get("provider",""))
    phone=str(data.get("payer_phone","")).strip()
    ref=str(data.get("transaction_ref","")).strip()
    if provider not in ("Airtel Money","Moov Money") or not phone or not ref:
        return jsonify(error="Opérateur, téléphone et référence de transaction obligatoires"),400
    with db() as c:
        method=c.execute("SELECT enabled FROM payment_settings WHERE provider=?",(provider,)).fetchone()
        ticket=c.execute("SELECT id,payment_status FROM tickets WHERE id=?",(ticket_id,)).fetchone()
        if not method or not method["enabled"]: return jsonify(error="Ce moyen de paiement n'est pas disponible"),400
        if not ticket: return jsonify(error="Billet introuvable"),404
        try:
            c.execute("""INSERT INTO payment_reports(ticket_id,provider,payer_phone,transaction_ref,created_at)
              VALUES(?,?,?,?,?)""",(ticket_id,provider,phone,ref,datetime.now(timezone.utc).isoformat()))
        except sqlite3.IntegrityError:
            return jsonify(error="Cette référence de transaction a déjà été soumise"),409
    return jsonify(ok=True,message="Déclaration reçue. Le paiement doit être vérifié avant activation du billet.")

@app.post("/api/admin/verify-payment/<int:report_id>")
@login_required
def verify_payment(report_id):
    u=current_user()
    if u["role"]!="admin": return jsonify(error="Accès administrateur requis"),403
    data=request.get_json(force=True)
    decision=data.get("decision")
    if decision not in ("approve","reject"): return jsonify(error="Décision invalide"),400
    with db() as c:
        report=c.execute("SELECT * FROM payment_reports WHERE id=?",(report_id,)).fetchone()
        if not report: return jsonify(error="Déclaration introuvable"),404
        if report["status"]!="pending": return jsonify(error="Déclaration déjà traitée"),409
        if decision=="approve":
            t=c.execute("SELECT t.*,e.organizer_id FROM tickets t JOIN events e ON e.id=t.event_id WHERE t.id=?",
                        (report["ticket_id"],)).fetchone()
            if t["payment_status"]!="paid":
                gross=t["price"]; commission=round(gross*COMMISSION_RATE); due=gross-commission
                c.execute("UPDATE tickets SET payment_status='paid' WHERE id=?",(t["id"],))
                c.execute("INSERT INTO settlements(event_id,ticket_id,gross,commission,organizer_due) VALUES(?,?,?,?,?)",
                          (t["event_id"],t["id"],gross,commission,due))
            c.execute("UPDATE payment_reports SET status='approved',reviewed_by=? WHERE id=?",(u["id"],report_id))
        else:
            c.execute("UPDATE payment_reports SET status='rejected',reviewed_by=? WHERE id=?",(u["id"],report_id))
    return jsonify(ok=True,message="Paiement traité. Vérification manuelle effectuée par l'administrateur.")

@app.get("/api/admin/payment-reports")
@login_required
def admin_payment_reports():
    if current_user()["role"]!="admin": return jsonify(error="Accès administrateur requis"),403
    with db() as c:
        rows=c.execute("""SELECT p.*,t.buyer_name,t.price,t.token FROM payment_reports p
          JOIN tickets t ON t.id=p.ticket_id ORDER BY p.id DESC""").fetchall()
    return jsonify(reports=[dict(r) for r in rows])

@app.get("/health")
def health(): return jsonify(status="ok")

if __name__=="__main__":
    init_db()
    app.run(host="127.0.0.1",port=int(os.environ.get("PORT",5000)),debug=False)
