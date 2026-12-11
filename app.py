from flask import Flask, render_template, request, redirect, url_for, flash, session, jsonify
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from flask_mail import Mail, Message as EmailMessage
from flask_migrate import Migrate
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from sqlalchemy import func
from datetime import datetime, timedelta
from threading import Thread
from functools import wraps
import os
import re
import secrets
from dotenv import load_dotenv
import anthropic
from google import genai
from mpesa_service import MpesaService
from paystack_service import PaystackService
from stripe_service import StripeService
from markets import MARKET, MARKET_SITES, money
import cloudinary
import cloudinary.uploader

load_dotenv()

app = Flask(__name__) 


app.config['GA_MEASUREMENT_ID'] = os.environ.get('GA_MEASUREMENT_ID')

@app.context_processor 
def inject_ga_id():
    return dict(ga_id=app.config.get('GA_MEASUREMENT_ID'))

@app.context_processor
def inject_market():
    return dict(market=MARKET, market_sites=MARKET_SITES)

app.jinja_env.filters['money'] = money

# ── Core config ──────────────────────────────────────────────────────────────
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'fallback-dev-key-change-in-production')

database_url = os.environ.get('DATABASE_URL', 'sqlite:///ecommerce.db')
if database_url.startswith('postgres://'):
    database_url = database_url.replace('postgres://', 'postgresql://', 1)
if 'postgresql' in database_url and 'sslmode' not in database_url:
    database_url += '?sslmode=require'
app.config['SQLALCHEMY_DATABASE_URI'] = database_url
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {
    'pool_pre_ping': True,
    'pool_recycle': 300,
}
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['WTF_CSRF_ENABLED'] = False
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024

# ── Cloudinary config ────────────────────────────────────────────────────────
cloudinary.config(
    cloud_name=os.getenv('CLOUDINARY_CLOUD_NAME'),
    api_key=os.getenv('CLOUDINARY_API_KEY'),
    api_secret=os.getenv('CLOUDINARY_API_SECRET')
)

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp'}

# ── Mail config ──────────────────────────────────────────────────────────────
app.config['MAIL_SERVER'] = 'smtp-relay.brevo.com'
app.config['MAIL_PORT'] = 587
app.config['MAIL_USE_SSL'] = False
app.config['MAIL_USE_TLS'] = True
app.config['MAIL_USERNAME'] = os.environ.get('MAIL_USERNAME', 'ikendi377@gmail.com')
app.config['MAIL_PASSWORD'] = os.environ.get('BREVO_API_KEY')
app.config['MAIL_DEFAULT_SENDER'] = os.environ.get('MAIL_USERNAME', 'ikendi377@gmail.com')
app.config['ADMIN_EMAIL'] = os.environ.get('ADMIN_EMAIL', 'ikendi377@gmail.com')

ADMIN_USERNAME = os.getenv('ADMIN_USERNAME', 'administrator')
ADMIN_PASSWORD = os.getenv('ADMIN_PASSWORD')
if not ADMIN_PASSWORD:
    print("⚠️  WARNING: ADMIN_PASSWORD not set — admin login is disabled until you set it.")

ANTHROPIC_API_KEY = os.getenv('ANTHROPIC_API_KEY')
if not ANTHROPIC_API_KEY:
    print("⚠️  WARNING: ANTHROPIC_API_KEY not found in environment variables!")

GEMINI_API_KEY = os.getenv('GEMINI_API_KEY')
if not GEMINI_API_KEY:
    print("⚠️  WARNING: GEMINI_API_KEY not found in environment variables!")

# ── Extensions ───────────────────────────────────────────────────────────────
db = SQLAlchemy(app)
migrate = Migrate(app, db)
mail = Mail(app)
login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'
login_manager.login_message = 'Please log in to access this page.'
login_manager.login_message_category = 'info'

try:
    claude_client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    print("✅ Claude AI initialized successfully!")
except Exception as e:
    print(f"❌ Error initializing Claude: {str(e)}")
    claude_client = None

try:
    gemini_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None
    if gemini_client:
        print("✅ Gemini AI initialized successfully!")
except Exception as e:
    print(f"❌ Error initializing Gemini: {str(e)}")
    gemini_client = None

mpesa = MpesaService()
paystack = PaystackService(MARKET['currency_code'])
stripe_pay = StripeService(MARKET['currency_code'])


# ── Helpers ──────────────────────────────────────────────────────────────────

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def upload_image_to_cloudinary(file):
    try:
        result = cloudinary.uploader.upload(
            file,
            folder="tradioai_products",
            transformation=[{"width": 800, "height": 800, "crop": "limit"}]
        )
        return result['secure_url']
    except Exception as e:
        print(f"❌ Cloudinary upload error: {str(e)}")
        return None


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get('is_admin'):
            flash('Admin access required.', 'error')
            return redirect(url_for('admin_login'))
        return f(*args, **kwargs)
    return decorated


# ── Async email ──────────────────────────────────────────────────────────────

def send_async_email(app, msg):
    with app.app_context():
        try:
            mail.send(msg)
            print("✅ EMAIL SENT SUCCESSFULLY!")
        except Exception as e:
            print(f"❌ ERROR SENDING EMAIL: {str(e)}")
            import traceback
            traceback.print_exc()


import requests as http_requests

def send_email(subject, recipient, html_body):
    try:
        recipients = [recipient] if isinstance(recipient, str) else recipient
        api_key = os.environ.get('BREVO_API_KEY')
        for r in recipients:
            payload = {
                "sender": {"name": "kairuAI", "email": "ikendi377@gmail.com"},
                "to": [{"email": r}],
                "subject": subject,
                "htmlContent": html_body
            }
            response = http_requests.post(
                "https://api.brevo.com/v3/smtp/email",
                headers={
                    "accept": "application/json",
                    "content-type": "application/json",
                    "api-key": api_key
                },
                json=payload,
                timeout=10
            )
            if response.status_code == 201:
                print(f"✅ Email sent to {r}")
            else:
                print(f"❌ Brevo error: {response.status_code} - {response.text}")
    except Exception as e:
        print(f"❌ Error sending email: {str(e)}")


# ── Database Models ──────────────────────────────────────────────────────────

class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    phone = db.Column(db.String(20))
    address = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    reset_token = db.Column(db.String(100), unique=True, nullable=True)
    reset_token_expiry = db.Column(db.DateTime, nullable=True)
    orders = db.relationship('Order', backref='customer', lazy=True)
    messages_sent = db.relationship('Message', foreign_keys='Message.sender_id', backref='sender', lazy=True)
    messages_received = db.relationship('Message', foreign_keys='Message.receiver_id', backref='receiver', lazy=True)


class Category(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    products = db.relationship('Product', backref='category', lazy=True)


class Product(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    price = db.Column(db.Float, nullable=False)
    stock = db.Column(db.Integer, default=0)
    image_url = db.Column(db.String(500))
    category_id = db.Column(db.Integer, db.ForeignKey('category.id'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    @property
    def image_path(self):
        PLACEHOLDER = 'https://placehold.co/400x300?text=No+Image'
        if not self.image_url:
            return PLACEHOLDER
        if self.image_url.startswith('http://') or self.image_url.startswith('https://'):
            return self.image_url
        return PLACEHOLDER


class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    total_amount = db.Column(db.Float, nullable=False)
    status = db.Column(db.String(50), default='pending')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    items = db.relationship('OrderItem', backref='order', lazy=True)


class OrderItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id'), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    price = db.Column(db.Float, nullable=False)
    product = db.relationship('Product', backref='order_items')


class Message(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sender_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    receiver_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    content = db.Column(db.Text, nullable=False)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)
    is_read = db.Column(db.Boolean, default=False)


class Transaction(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id'), nullable=False)
    checkout_request_id = db.Column(db.String(100), unique=True)
    mpesa_receipt_number = db.Column(db.String(50))
    phone_number = db.Column(db.String(15), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    status = db.Column(db.String(20), default='pending')
    result_desc = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    order = db.relationship('Order', backref='transactions')


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


# ── Email notifications ──────────────────────────────────────────────────────

def send_signup_notification(user):
    subject = f"🎉 New Customer Signup - {user.username}"
    html_body = f"""
    <body style="font-family:Arial,sans-serif;padding:20px;background:#f4f4f4">
    <div style="max-width:600px;margin:0 auto;background:#fff;padding:30px;border-radius:10px">
        <h2 style="color:#667eea">🎉 New Customer Registration</h2>
        <p>A new customer has signed up on KairuAI!</p>
        <div style="background:#f8f9fa;padding:20px;border-left:4px solid #667eea;border-radius:5px">
            <p><strong>Username:</strong> {user.username}</p>
            <p><strong>Email:</strong> {user.email}</p>
            <p><strong>Phone:</strong> {user.phone or 'Not provided'}</p>
            <p><strong>Registered:</strong> {user.created_at.strftime('%Y-%m-%d %H:%M:%S')}</p>
        </div>
    </div></body>"""
    send_email(subject, app.config['ADMIN_EMAIL'], html_body)


def send_login_notification(user):
    subject = f"🔐 Customer Login - {user.username}"
    html_body = f"""
    <body style="font-family:Arial,sans-serif;padding:20px;background:#f4f4f4">
    <div style="max-width:600px;margin:0 auto;background:#fff;padding:30px;border-radius:10px">
        <h2 style="color:#667eea">🔐 Customer Login</h2>
        <div style="background:#f8f9fa;padding:20px;border-left:4px solid #667eea;border-radius:5px">
            <p><strong>Username:</strong> {user.username}</p>
            <p><strong>Email:</strong> {user.email}</p>
            <p><strong>Login Time:</strong> {datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')}</p>
        </div>
    </div></body>"""
    send_email(subject, app.config['ADMIN_EMAIL'], html_body)


def send_order_notification(order):
    items_html = "".join(f"""
        <tr>
            <td style="padding:10px;border-bottom:1px solid #e1e5e9">{i.product.name}</td>
            <td style="padding:10px;border-bottom:1px solid #e1e5e9;text-align:center">{i.quantity}</td>
            <td style="padding:10px;border-bottom:1px solid #e1e5e9;text-align:right">{money(i.price)}</td>
            <td style="padding:10px;border-bottom:1px solid #e1e5e9;text-align:right;font-weight:600">{money(i.price*i.quantity)}</td>
        </tr>""" for i in order.items)

    subject = f"🛒 New Order #{order.id} - {order.customer.username}"
    html_body = f"""
    <body style="font-family:Arial,sans-serif;padding:20px;background:#f4f4f4">
    <div style="max-width:650px;margin:0 auto;background:#fff;padding:30px;border-radius:10px">
        <h2 style="color:#667eea">🛒 New Order Received!</h2>
        <p><strong>Customer:</strong> {order.customer.username} ({order.customer.email})</p>
        <p><strong>Order ID:</strong> #{order.id} | <strong>Date:</strong> {order.created_at.strftime('%Y-%m-%d %H:%M')}</p>
        <table style="width:100%;border-collapse:collapse;margin:20px 0">
            <thead><tr style="background:#667eea;color:#fff">
                <th style="padding:10px;text-align:left">Product</th>
                <th style="padding:10px">Qty</th>
                <th style="padding:10px;text-align:right">Price</th>
                <th style="padding:10px;text-align:right">Subtotal</th>
            </tr></thead>
            <tbody>{items_html}</tbody>
        </table>
        <div style="background:linear-gradient(135deg,#667eea,#764ba2);color:#fff;padding:20px;border-radius:8px;text-align:right">
            <h3 style="margin:0;font-size:24px">Total: {money(order.total_amount)}</h3>
        </div>
    </div></body>"""
    send_email(subject, app.config['ADMIN_EMAIL'], html_body)


def send_chat_notification(message):
    subject = f"💬 New Chat Message - {message.sender.username}"
    html_body = f"""
    <body style="font-family:Arial,sans-serif;padding:20px;background:#f4f4f4">
    <div style="max-width:600px;margin:0 auto;background:#fff;padding:30px;border-radius:10px">
        <h2 style="color:#667eea">💬 New Customer Message</h2>
        <div style="background:#f8f9fa;padding:20px;border-left:4px solid #667eea;border-radius:5px">
            <p><strong>From:</strong> {message.sender.username} ({message.sender.email})</p>
            <p><strong>Time:</strong> {message.timestamp.strftime('%Y-%m-%d %H:%M:%S')}</p>
        </div>
        <div style="border:2px solid #667eea;border-radius:8px;padding:20px;margin-top:20px">
            <p style="margin:0">{message.content}</p>
        </div>
    </div></body>"""
    send_email(subject, app.config['ADMIN_EMAIL'], html_body)


def send_password_reset_email(user, token):
    reset_url = url_for('reset_password', token=token, _external=True)
    subject = "🔑 Password Reset - kairuAI"
    html_body = f"""
    <body style="font-family:Arial,sans-serif;padding:20px;background:#f4f4f4">
    <div style="max-width:600px;margin:0 auto;background:#fff;padding:30px;border-radius:10px">
        <h2 style="color:#667eea">🔑 Reset Your Password</h2>
        <p>Hi <strong>{user.username}</strong>,</p>
        <p>You requested a password reset for your kairuAI account. Click the button below to set a new password.</p>
        <div style="text-align:center;margin:30px 0">
            <a href="{reset_url}" style="background:linear-gradient(135deg,#667eea,#764ba2);color:#fff;padding:14px 32px;border-radius:25px;text-decoration:none;font-weight:700;font-size:16px">
                Reset My Password
            </a>
        </div>
        <p style="color:#999;font-size:13px">This link expires in <strong>1 hour</strong>. If you did not request this, you can safely ignore this email.</p>
        <p style="color:#bbb;font-size:12px;word-break:break-all">Or copy this link: {reset_url}</p>
    </div></body>"""
    send_email(subject, user.email, html_body)


# ── Rule-based chatbot ───────────────────────────────────────────────────────

def simple_chatbot_response(message, user):
    msg = message.lower()

    if re.search(r'\b(hi|hello|hey|good morning|good afternoon|good evening|jambo|habari)\b', msg):
        return f"Hello {user.username}! 👋 Welcome to KairuAI. How can I assist you today?"

    if re.search(r'\b(thank|thanks|asante)\b', msg):
        return "You're very welcome! 😊 Anything else I can help with?"

    if re.search(r'\b(help|what can you|how do you work)\b', msg):
        return "🤖 I can help you find products, check prices, track orders, and more. Just ask!"

    duka_cat = Category.query.filter_by(name='Duka').first()
    duka_id = duka_cat.id if duka_cat else 6

    category_map = {
        r'\b(cement|mabati|iron sheet|steel|construction|building)\b': (1, "🏗️ Construction Materials"),
        r'\b(food|beans|flour|vegetable|fruit|maize|potato|produce)\b': (2, "🌾 Fresh Produce"),
        r'\b(shoes|dress|fashion|clothes|lotion|nivea|jeans|sandal)\b': (3, "👗 Fashion & Cosmetics"),
        r'\b(phone|smartphone|itel|tecno|redmi|charger|electronics|bulb)\b': (4, "📱 Electronics"),
        r'\b(car|auto|spare part|engine|oil|brake|tire|motorbike|vehicle)\b': (5, "🚗 Auto Parts"),
        r'\b(duka|bar soap|omo|ariel|blue band|cooking oil|unga|sugar|rice|royco|cigarette|sigara|matchbox|kiberiti|kerosene|paraffin|candle|mshumaa|detergent|washing powder|kimbo|salit|menengai|lifebuoy|sunlight)\b': (duka_id, "🛒 Duka"),
    }

    for pattern, (cat_id, label) in category_map.items():
        if re.search(pattern, msg):
            products = Product.query.filter_by(category_id=cat_id).filter(Product.stock > 0).limit(8).all()
            if products:
                lines = "\n".join(f"• **{p.name}** — {money(p.price)} ({p.stock} in stock)" for p in products)
                return f"{label} Available:\n\n{lines}"
            return f"{label}: Currently restocking. Check back soon!"

    if re.search(r'\b(order|track|status|delivery)\b', msg):
        orders = Order.query.filter_by(user_id=user.id).order_by(Order.created_at.desc()).limit(5).all()
        if orders:
            lines = "\n".join(
                f"• Order #{o.id} — {o.status.upper()} — {money(o.total_amount)} — {o.created_at.strftime('%b %d, %Y')}"
                for o in orders)
            return f"📦 Your Recent Orders:\n\n{lines}"
        return "📦 You haven't placed any orders yet."

    return None


# ── Claude AI chatbot ────────────────────────────────────────────────────────

def claude_chatbot_response(message, user):
    if not claude_client:
        return "Sorry, AI service is temporarily unavailable."
    try:
        orders = Order.query.filter_by(user_id=user.id).all()
        order_ctx = f"Customer has {len(orders)} orders."
        if orders:
            latest = orders[-1]
            order_ctx += f" Latest: #{latest.id}, {latest.status}, {money(latest.total_amount)}."

        products = Product.query.filter(Product.stock > 0).limit(20).all()
        prod_summary = {}
        for cat in Category.query.all():
            cp = [p for p in products if p.category_id == cat.id]
            if cp:
                prod_summary[cat.name] = [f"{p.name} - {money(p.price)}" for p in cp[:4]]

        system = f"""You are a friendly shopping assistant for KairuAI ({MARKET['name']}).
Customer: {user.username} | {order_ctx}
Available products:\n"""
        for cat, prods in prod_summary.items():
            system += f"\n{cat}:\n" + "\n".join(f"  • {p}" for p in prods)
        system += f"\n\nBe concise, warm, use {MARKET['currency_code']} amounts exactly as listed ({MARKET['currency_symbol']}). Only recommend available products."

        resp = claude_client.messages.create(
            model="claude-sonnet-4-20250514",
            max_tokens=600,
            temperature=0.7,
            system=system,
            messages=[{"role": "user", "content": message}]
        )
        return resp.content[0].text
    except Exception as e:
        print(f"Claude error: {e}")
        return "I'm having trouble right now. Please try again shortly."


# ── B2B order-taking chatbot ─────────────────────────────────────────────────
from b2b_chatbot import init_b2b_chatbot

init_b2b_chatbot(
    app=app,
    db=db,
    Product=Product,
    Category=Category,
    send_email=send_email,
    claude_client=claude_client,
    admin_email=app.config['ADMIN_EMAIL'],
    admin_required=admin_required,
)

from b2b_agent_chatbot import init_b2b_agent_chatbot

init_b2b_agent_chatbot(
    app=app,
    db=db,
    Product=Product,
    Category=Category,
    send_email=send_email,
    claude_client=claude_client,
    admin_email=app.config['ADMIN_EMAIL'],
    admin_required=admin_required,
)

from b2b_gemini_agent_chatbot import init_b2b_gemini_agent_chatbot

init_b2b_gemini_agent_chatbot(
    app=app,
    db=db,
    Product=Product,
    Category=Category,
    send_email=send_email,
    gemini_client=gemini_client,
    admin_email=app.config['ADMIN_EMAIL'],
    admin_required=admin_required,
)

from supply_agent import init_supply_agent

init_supply_agent(
    app=app,
    db=db,
    Product=Product,
    Category=Category,
    gemini_client=gemini_client,
    admin_required=admin_required,
    send_email=send_email,
    admin_email=app.config['ADMIN_EMAIL'],
)


# ════════════════════════════════════════════════════════════════════════════
# ADMIN ROUTES
# ════════════════════════════════════════════════════════════════════════════

@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if session.get('is_admin'):
        return redirect(url_for('admin_dashboard'))
    if request.method == 'POST':
        uname = request.form.get('username', '').strip()
        pwd = request.form.get('password', '')
        if ADMIN_PASSWORD and uname == ADMIN_USERNAME and pwd == ADMIN_PASSWORD:
            session['is_admin'] = True
            session.permanent = True
            flash('Welcome, Admin!', 'success')
            return redirect(url_for('admin_dashboard'))
        flash('Invalid admin credentials.', 'error')
    return render_template('admin/login.html')


@app.route('/admin/logout')
def admin_logout():
    session.pop('is_admin', None)
    flash('Admin logged out.', 'info')
    return redirect(url_for('admin_login'))


@app.route('/admin')
@admin_required
def admin_dashboard():
    stats = {
        'products': Product.query.count(),
        'categories': Category.query.count(),
        'orders': Order.query.count(),
        'users': User.query.count(),
        'revenue': db.session.query(db.func.sum(Order.total_amount)).filter_by(status='paid').scalar() or 0,
        'pending_orders': Order.query.filter_by(status='pending').count(),
    }
    recent_orders = Order.query.order_by(Order.created_at.desc()).limit(5).all()
    return render_template('admin/dashboard.html', stats=stats, recent_orders=recent_orders)


@app.route('/admin/products')
@admin_required
def admin_products():
    category_id = request.args.get('category_id', type=int)
    search = request.args.get('search', '').strip()
    query = Product.query
    if category_id:
        query = query.filter_by(category_id=category_id)
    if search:
        query = query.filter(Product.name.ilike(f'%{search}%'))
    products = query.order_by(Product.name).all()
    categories = Category.query.all()
    return render_template('admin/products.html', products=products,
                           categories=categories, selected_category=category_id, search=search)


@app.route('/admin/products/new', methods=['GET', 'POST'])
@admin_required
def admin_add_product():
    categories = Category.query.all()
    if request.method == 'POST':
        try:
            name = request.form['name'].strip()
            description = request.form.get('description', '').strip()
            price = float(request.form['price'])
            stock = int(request.form.get('stock', 0))
            category_id = int(request.form['category_id'])
            image_url = None
            file = request.files.get('image')
            if file and file.filename and allowed_file(file.filename):
                image_url = upload_image_to_cloudinary(file)
                if not image_url:
                    flash('Image upload failed. Product saved without image.', 'warning')
            elif request.form.get('image_url'):
                image_url = request.form['image_url'].strip()
            product = Product(name=name, description=description, price=price,
                              stock=stock, category_id=category_id, image_url=image_url)
            db.session.add(product)
            db.session.commit()
            flash(f'Product "{name}" added successfully!', 'success')
            return redirect(url_for('admin_products'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error adding product: {str(e)}', 'error')
    return render_template('admin/product_form.html', product=None, categories=categories, action='Add')


@app.route('/admin/products/<int:product_id>/edit', methods=['GET', 'POST'])
@admin_required
def admin_edit_product(product_id):
    product = Product.query.get_or_404(product_id)
    categories = Category.query.all()
    if request.method == 'POST':
        try:
            product.name = request.form['name'].strip()
            product.description = request.form.get('description', '').strip()
            product.price = float(request.form['price'])
            product.stock = int(request.form.get('stock', 0))
            product.category_id = int(request.form['category_id'])
            file = request.files.get('image')
            if file and file.filename and allowed_file(file.filename):
                new_url = upload_image_to_cloudinary(file)
                if new_url:
                    product.image_url = new_url
                else:
                    flash('Image upload failed. Keeping existing image.', 'warning')
            elif request.form.get('image_url'):
                product.image_url = request.form['image_url'].strip()
            db.session.commit()
            flash(f'Product "{product.name}" updated successfully!', 'success')
            return redirect(url_for('admin_products'))
        except Exception as e:
            db.session.rollback()
            flash(f'Error updating product: {str(e)}', 'error')
    return render_template('admin/product_form.html', product=product, categories=categories, action='Edit')


@app.route('/admin/products/<int:product_id>/delete', methods=['POST'])
@admin_required
def admin_delete_product(product_id):
    product = Product.query.get_or_404(product_id)
    try:
        db.session.delete(product)
        db.session.commit()
        flash(f'Product "{product.name}" deleted.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Error deleting product: {str(e)}', 'error')
    return redirect(url_for('admin_products'))


@app.route('/admin/products/<int:product_id>/update-price', methods=['POST'])
@admin_required
def admin_update_price(product_id):
    product = Product.query.get_or_404(product_id)
    try:
        data = request.get_json()
        product.price = float(data['price'])
        db.session.commit()
        return jsonify({'success': True, 'price': product.price})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 400


@app.route('/admin/products/<int:product_id>/update-stock', methods=['POST'])
@admin_required
def admin_update_stock(product_id):
    product = Product.query.get_or_404(product_id)
    try:
        data = request.get_json()
        product.stock = int(data['stock'])
        db.session.commit()
        return jsonify({'success': True, 'stock': product.stock})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 400


@app.route('/admin/categories')
@admin_required
def admin_categories():
    categories = Category.query.all()
    return render_template('admin/categories.html', categories=categories)


@app.route('/admin/categories/new', methods=['GET', 'POST'])
@admin_required
def admin_add_category():
    if request.method == 'POST':
        name = request.form['name'].strip()
        description = request.form.get('description', '').strip()
        if name:
            cat = Category(name=name, description=description)
            db.session.add(cat)
            db.session.commit()
            flash(f'Category "{name}" added!', 'success')
            return redirect(url_for('admin_categories'))
        flash('Category name is required.', 'error')
    return render_template('admin/category_form.html', category=None, action='Add')


@app.route('/admin/categories/<int:cat_id>/edit', methods=['GET', 'POST'])
@admin_required
def admin_edit_category(cat_id):
    cat = Category.query.get_or_404(cat_id)
    if request.method == 'POST':
        cat.name = request.form['name'].strip()
        cat.description = request.form.get('description', '').strip()
        db.session.commit()
        flash('Category updated!', 'success')
        return redirect(url_for('admin_categories'))
    return render_template('admin/category_form.html', category=cat, action='Edit')


@app.route('/admin/categories/<int:cat_id>/delete', methods=['POST'])
@admin_required
def admin_delete_category(cat_id):
    cat = Category.query.get_or_404(cat_id)
    if cat.products:
        flash('Cannot delete category with existing products. Move or delete products first.', 'error')
        return redirect(url_for('admin_categories'))
    db.session.delete(cat)
    db.session.commit()
    flash('Category deleted.', 'success')
    return redirect(url_for('admin_categories'))


@app.route('/admin/orders')
@admin_required
def admin_orders():
    status_filter = request.args.get('status', '')
    query = Order.query
    if status_filter:
        query = query.filter_by(status=status_filter)
    orders = query.order_by(Order.created_at.desc()).all()
    return render_template('admin/orders.html', orders=orders, status_filter=status_filter)


@app.route('/admin/orders/<int:order_id>/status', methods=['POST'])
@admin_required
def admin_update_order_status(order_id):
    order = Order.query.get_or_404(order_id)
    new_status = request.form.get('status')
    allowed = ['pending', 'paid', 'processing', 'shipped', 'delivered', 'cancelled']
    if new_status in allowed:
        order.status = new_status
        db.session.commit()
        flash(f'Order #{order_id} status updated to {new_status}.', 'success')
    else:
        flash('Invalid status.', 'error')
    return redirect(url_for('admin_orders'))


@app.route('/admin/users')
@admin_required
def admin_users():
    users = User.query.order_by(User.created_at.desc()).all()
    return render_template('admin/users.html', users=users)


# ════════════════════════════════════════════════════════════════════════════
# CUSTOMER ROUTES
# ════════════════════════════════════════════════════════════════════════════

# ── Featured products rotation ──────────────────────────────────────────────
# The homepage shows FEATURED_COUNT products and moves on to the next batch every
# FEATURED_ROTATION_HOURS hours, looping back to the start after the last product.
# Which batch to show is worked out from the clock alone, so every visitor sees the
# same products at the same time, nothing is stored, and it survives restarts.
FEATURED_COUNT = 9
FEATURED_ROTATION_HOURS = 3
EAT_OFFSET = timedelta(hours=3)  # East Africa Time is UTC+3 with no daylight saving


def featured_rotation_slot(now_utc=None):
    """Number of the current 3-hour block. Blocks start at 00:00, 03:00, 06:00 ...
    East Africa Time (the +3h shift lines the block edges up with EAT)."""
    now_utc = now_utc or datetime.utcnow()
    seconds = int(((now_utc + EAT_OFFSET) - datetime(1970, 1, 1)).total_seconds())
    return seconds // (FEATURED_ROTATION_HOURS * 3600)


def pick_featured_ids(rows, slot, count=FEATURED_COUNT):
    """rows: (product_id, category_id) pairs, sorted by category then product.
    Spreads every category evenly along one long list (a category with 30 products
    gets a product roughly every 1/30th of the list, one with 4 every 1/4th), so each
    batch is a fair mix instead of nine of the same kind. Then takes `count` products
    starting at this slot's position, wrapping around to the start."""
    by_category = {}
    for product_id, category_id in rows:
        by_category.setdefault(category_id, []).append(product_id)

    keyed = []
    for position, products in enumerate(by_category.values()):
        size = len(products)
        for index, product_id in enumerate(products):
            keyed.append(((index + 0.5) / size, position, product_id))
    keyed.sort()
    ordered = [product_id for _, _, product_id in keyed]

    total = len(ordered)
    if total <= count:
        return ordered
    start = (slot * count) % total
    return [ordered[(start + k) % total] for k in range(count)]


@app.route('/')
def home():
    categories = Category.query.all()
    rows = db.session.query(Product.id, Product.category_id).filter(
        Product.image_url.isnot(None),
        Product.image_url != '',
        Product.image_url.like('http%')
    ).order_by(Product.category_id, Product.id).all()

    chosen_ids = pick_featured_ids(rows, featured_rotation_slot())
    by_id = {p.id: p for p in Product.query.filter(Product.id.in_(chosen_ids)).all()} if chosen_ids else {}
    featured_products = [by_id[i] for i in chosen_ids if i in by_id]
    return render_template('home.html', categories=categories, products=featured_products)


@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        try:
            username = request.form.get('username', '').strip()
            email = request.form.get('email', '').strip()
            password = request.form.get('password', '')
            phone = request.form.get('phone', '').strip()
            address = request.form.get('address', '').strip()
            if not username or not email or not password:
                flash('Username, email, and password are required', 'error')
                return render_template('signup.html')
            if len(password) < 6:
                flash('Password must be at least 6 characters long', 'error')
                return render_template('signup.html')
            if User.query.filter_by(username=username).first():
                flash('Username already exists.', 'error')
                return render_template('signup.html')
            if User.query.filter_by(email=email).first():
                flash('Email already exists.', 'error')
                return render_template('signup.html')
            user = User(username=username, email=email,
                        password_hash=generate_password_hash(password),
                        phone=phone or None, address=address or None)
            db.session.add(user)
            db.session.commit()
            send_signup_notification(user)
            flash('Registration successful! Please log in.', 'success')
            return redirect(url_for('login'))
        except Exception as e:
            db.session.rollback()
            flash(f'Registration failed: {str(e)}', 'error')
    return render_template('signup.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        try:
            username = request.form.get('username', '').strip()
            password = request.form.get('password', '')
            if not username or not password:
                flash('Username and password are required', 'error')
                return render_template('login.html')
            user = User.query.filter_by(username=username).first()
            if user and check_password_hash(user.password_hash, password):
                login_user(user, remember=True)
                send_login_notification(user)
                flash('Login successful!', 'success')
                next_page = request.args.get('next')
                return redirect(next_page or url_for('home'))
            flash('Invalid username or password', 'error')
        except Exception as e:
            flash(f'Login failed: {str(e)}', 'error')
    return render_template('login.html')


@app.route('/logout')
@login_required
def logout():
    logout_user()
    flash('You have been logged out.', 'info')
    return redirect(url_for('home'))


@app.route('/profile')
@login_required
def profile():
    return render_template('profile.html', user=current_user)


# ── Forgot / Reset Password ──────────────────────────────────────────────────

@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    if current_user.is_authenticated:
        return redirect(url_for('home'))
    if request.method == 'POST':
        email = request.form.get('email', '').strip()
        user = User.query.filter_by(email=email).first()
        if user:
            token = secrets.token_urlsafe(32)
            user.reset_token = token
            user.reset_token_expiry = datetime.utcnow() + timedelta(hours=1)
            db.session.commit()
            send_password_reset_email(user, token)
        flash('If that email is registered, a reset link has been sent. Check your inbox.', 'info')
        return redirect(url_for('login'))
    return render_template('forgot_password.html')


@app.route('/reset-password/<token>', methods=['GET', 'POST'])
def reset_password(token):
    if current_user.is_authenticated:
        return redirect(url_for('home'))
    user = User.query.filter_by(reset_token=token).first()
    if not user or not user.reset_token_expiry or user.reset_token_expiry < datetime.utcnow():
        flash('This reset link is invalid or has expired. Please request a new one.', 'error')
        return redirect(url_for('forgot_password'))
    if request.method == 'POST':
        password = request.form.get('password', '')
        confirm = request.form.get('confirm_password', '')
        if len(password) < 6:
            flash('Password must be at least 6 characters.', 'error')
            return render_template('reset_password.html', token=token)
        if password != confirm:
            flash('Passwords do not match.', 'error')
            return render_template('reset_password.html', token=token)
        user.password_hash = generate_password_hash(password)
        user.reset_token = None
        user.reset_token_expiry = None
        db.session.commit()
        flash('Password reset successful! You can now log in.', 'success')
        return redirect(url_for('login'))
    return render_template('reset_password.html', token=token)


# ── Purchase History ─────────────────────────────────────────────────────────

@app.route('/purchase-history')
@login_required
def purchase_history():
    history = (
        db.session.query(
            Product,
            func.sum(OrderItem.quantity).label('total_qty'),
            func.sum(OrderItem.quantity * OrderItem.price).label('total_spent'),
            func.max(Order.created_at).label('last_ordered')
        )
        .join(OrderItem, OrderItem.product_id == Product.id)
        .join(Order, Order.id == OrderItem.order_id)
        .filter(Order.user_id == current_user.id)
        .group_by(Product.id)
        .order_by(func.sum(OrderItem.quantity).desc())
        .all()
    )
    return render_template('purchase_history.html', history=history)


@app.route('/reorder/<int:product_id>', methods=['POST'])
@login_required
def reorder(product_id):
    product = Product.query.get_or_404(product_id)
    if product.stock < 1:
        flash(f'Sorry, {product.name} is currently out of stock.', 'error')
        return redirect(url_for('purchase_history'))
    qty = int(request.form.get('quantity', 1))
    qty = max(1, min(qty, product.stock))
    if 'cart' not in session:
        session['cart'] = {}
    session['cart'][str(product_id)] = session['cart'].get(str(product_id), 0) + qty
    session.modified = True
    flash(f'Added {qty}x {product.name} to cart!', 'success')
    return redirect(url_for('purchase_history'))


@app.route('/category/<int:category_id>')
def category_products(category_id):
    category = Category.query.get_or_404(category_id)
    products = Product.query.filter_by(category_id=category_id).filter(
        Product.image_url.isnot(None),
        Product.image_url != '',
        Product.image_url.like('http%')
    ).all()
    return render_template('category.html', category=category, products=products)


@app.route('/product/<int:product_id>')
def product_detail(product_id):
    product = Product.query.get_or_404(product_id)
    return render_template('product.html', product=product)


@app.route('/add_to_cart/<int:product_id>', methods=['GET', 'POST'])
@login_required
def add_to_cart(product_id):
    if request.method == 'POST':
        try:
            quantity = int(request.form.get('quantity', 1))
            if quantity < 1:
                flash('Quantity must be at least 1', 'error')
                return redirect(url_for('product_detail', product_id=product_id))
        except (ValueError, TypeError):
            flash('Invalid quantity', 'error')
            return redirect(url_for('product_detail', product_id=product_id))
    else:
        quantity = 1
    product = Product.query.get_or_404(product_id)
    if 'cart' not in session:
        session['cart'] = {}
    cart = session['cart']
    pid = str(product_id)
    cart[pid] = cart.get(pid, 0) + quantity
    session['cart'] = cart
    session.permanent = True
    flash(f'Added {quantity}x {product.name} to cart', 'success')
    return redirect(url_for('product_detail', product_id=product_id))


@app.route('/update_cart/<int:product_id>', methods=['POST'])
@login_required
def update_cart(product_id):
    try:
        data = request.get_json()
        quantity = int(data.get('quantity', 1))
        if quantity < 1:
            return jsonify({'success': False, 'message': 'Quantity must be at least 1'}), 400
        product = Product.query.get_or_404(product_id)
        if 'cart' not in session:
            session['cart'] = {}
        session['cart'][str(product_id)] = quantity
        session.modified = True
        subtotal = product.price * quantity
        total = sum(
            (Product.query.get(int(pid)).price * qty)
            for pid, qty in session['cart'].items()
            if Product.query.get(int(pid))
        )
        total_items = sum(session['cart'].values())
        return jsonify({'success': True, 'subtotal': subtotal, 'total': total, 'total_items': total_items})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@app.route('/remove_from_cart/<int:product_id>', methods=['POST'])
@login_required
def remove_from_cart(product_id):
    try:
        if 'cart' in session and str(product_id) in session['cart']:
            del session['cart'][str(product_id)]
            session.modified = True
            return jsonify({'success': True, 'message': 'Item removed'})
        return jsonify({'success': False, 'message': 'Item not found'}), 404
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@app.route('/cart')
@login_required
def view_cart():
    if 'cart' not in session:
        session['cart'] = {}
    cart_items, total = [], 0
    for pid, qty in session['cart'].items():
        p = Product.query.get(int(pid))
        if p:
            sub = p.price * qty
            cart_items.append({'product': p, 'quantity': qty, 'subtotal': sub})
            total += sub
    return render_template('cart.html', cart_items=cart_items, total=total)


@app.route('/checkout', methods=['POST'])
@login_required
def checkout():
    if 'cart' not in session or not session['cart']:
        flash('Your cart is empty', 'error')
        return redirect(url_for('view_cart'))
    try:
        total_amount = 0
        order = Order(user_id=current_user.id, total_amount=0, status='pending')
        db.session.add(order)
        db.session.flush()
        for pid, qty in session['cart'].items():
            p = Product.query.get(int(pid))
            if p and p.stock >= qty:
                db.session.add(OrderItem(order_id=order.id, product_id=p.id, quantity=qty, price=p.price))
                p.stock -= qty
                total_amount += p.price * qty
            else:
                flash(f'Insufficient stock for {p.name if p else "product"}', 'error')
                db.session.rollback()
                return redirect(url_for('view_cart'))
        order.total_amount = total_amount
        db.session.commit()
        session['cart'] = {}
        send_order_notification(order)
        flash('Order created! Please complete your payment.', 'info')
        return redirect(url_for('pay_order', order_id=order.id))
    except Exception as e:
        db.session.rollback()
        flash(f'Checkout failed: {str(e)}', 'error')
        return redirect(url_for('view_cart'))


@app.route('/orders')
@login_required
def order_history():
    orders = Order.query.filter_by(user_id=current_user.id).order_by(Order.created_at.desc()).all()
    return render_template('orders.html', orders=orders)


@app.route('/chat')
@login_required
def chat():
    messages = Message.query.filter(
        (Message.sender_id == current_user.id) | (Message.receiver_id == current_user.id)
    ).order_by(Message.timestamp.asc()).all()
    return render_template('chat.html', messages=messages)


@app.route('/send_message', methods=['POST'])
@login_required
def send_message():
    content = request.form.get('message', '').strip()
    if content:
        msg = Message(sender_id=current_user.id, receiver_id=None, content=content)
        db.session.add(msg)
        db.session.commit()
        send_chat_notification(msg)
        flash('Message sent!', 'success')
    else:
        flash('Message cannot be empty', 'error')
    return redirect(url_for('chat'))


@app.route('/api/messages')
@login_required
def get_messages():
    messages = Message.query.filter(
        (Message.sender_id == current_user.id) | (Message.receiver_id == current_user.id)
    ).order_by(Message.timestamp.asc()).all()
    return jsonify([{
        'id': m.id, 'sender_id': m.sender_id, 'content': m.content,
        'timestamp': m.timestamp.isoformat(),
        'sender_name': m.sender.username if m.sender else 'Admin'
    } for m in messages])


@app.route('/ai-chat', methods=['POST'])
@login_required
def ai_chat():
    try:
        user_message = request.json.get('message', '').strip()
        if not user_message:
            return jsonify({'error': 'Message is required'}), 400
        rule_resp = simple_chatbot_response(user_message, current_user)
        if rule_resp:
            db.session.add(Message(sender_id=current_user.id, receiver_id=None,
                                   content=f"USER: {user_message}\n\nASSISTANT: {rule_resp}"))
            db.session.commit()
            return jsonify({'response': rule_resp, 'success': True, 'powered_by': 'Rule-based AI'})
        claude_resp = claude_chatbot_response(user_message, current_user)
        if claude_resp:
            db.session.add(Message(sender_id=current_user.id, receiver_id=None,
                                   content=f"USER: {user_message}\n\nASSISTANT: {claude_resp}"))
            db.session.commit()
            return jsonify({'response': claude_resp, 'success': True, 'powered_by': 'Claude AI'})
        return jsonify({'response': "Try asking about products, prices, or orders!", 'success': True})
    except Exception as e:
        print(f"Chat error: {e}")
        return jsonify({'error': 'Error processing message.', 'success': False}), 500


@app.route('/ai-assistant')
@login_required
def ai_assistant_page():
    return render_template('ai_assistant.html')


@app.route('/pay-with-mpesa/<int:order_id>', methods=['GET', 'POST'])
@login_required
def pay_with_mpesa(order_id):
    if MARKET['payment'] != 'mpesa':
        return redirect(url_for('pay_order', order_id=order_id))
    order = Order.query.get_or_404(order_id)
    if order.user_id != current_user.id:
        flash('Unauthorized', 'error')
        return redirect(url_for('order_history'))
    if order.status == 'paid':
        flash('Order already paid', 'info')
        return redirect(url_for('order_history'))
    if request.method == 'POST':
        phone = request.form.get('phone_number')
        if not phone:
            flash('Phone number is required', 'error')
            return render_template('mpesa_payment.html', order=order)
        result = mpesa.stk_push(phone_number=phone, amount=order.total_amount,
                                account_reference=f"Order-{order.id}",
                                transaction_desc=f'Payment for Order #{order.id}')
        if result['success']:
            db.session.add(Transaction(order_id=order.id,
                                       checkout_request_id=result['checkout_request_id'],
                                       phone_number=phone, amount=order.total_amount, status='pending'))
            db.session.commit()
            flash('Payment request sent! Enter your M-Pesa PIN on your phone.', 'success')
            return redirect(url_for('payment_status', order_id=order.id))
        flash(f'Payment failed: {result["message"]}', 'error')
    return render_template('mpesa_payment.html', order=order)


# ── Payment dispatcher + Paystack (South Africa, Nigeria) ───────────────────

@app.route('/pay/<int:order_id>')
@login_required
def pay_order(order_id):
    order = Order.query.get_or_404(order_id)
    if order.user_id != current_user.id:
        flash('Unauthorized', 'error')
        return redirect(url_for('order_history'))
    if order.status == 'paid':
        flash('Order already paid', 'info')
        return redirect(url_for('order_history'))
    if MARKET['payment'] == 'mpesa':
        return redirect(url_for('pay_with_mpesa', order_id=order.id))
    if MARKET['payment'] == 'paystack':
        return redirect(url_for('pay_with_paystack', order_id=order.id))
    if MARKET['payment'] == 'stripe':
        return redirect(url_for('pay_with_stripe', order_id=order.id))
    if MARKET['payment'] == 'cod':
        flash('Order confirmed! You will pay in cash when your order is delivered.', 'success')
        return redirect(url_for('order_history'))
    flash('Your order is placed. Our team will contact you to arrange payment.', 'info')
    return redirect(url_for('order_history'))


@app.route('/pay-with-paystack/<int:order_id>')
@login_required
def pay_with_paystack(order_id):
    order = Order.query.get_or_404(order_id)
    if order.user_id != current_user.id:
        flash('Unauthorized', 'error')
        return redirect(url_for('order_history'))
    if order.status == 'paid':
        flash('Order already paid', 'info')
        return redirect(url_for('order_history'))
    reference = f"KAIRU-{order.id}-{secrets.token_hex(4)}"
    result = paystack.initialize(email=current_user.email, amount=order.total_amount,
                                 reference=reference, metadata={'order_id': order.id})
    if not result['success']:
        flash(f"Could not start payment: {result['message']}", 'error')
        return redirect(url_for('order_history'))
    db.session.add(Transaction(order_id=order.id, checkout_request_id=reference,
                               phone_number=(current_user.phone or 'n/a')[:15],
                               amount=order.total_amount, status='pending'))
    db.session.commit()
    return redirect(result['authorization_url'])


def _settle_paystack(txn):
    """Verify a Paystack payment server-side and update the order. Safe to call repeatedly."""
    if txn.status == 'completed':
        return
    result = paystack.verify(txn.checkout_request_id)
    if not result['success']:
        return  # leave pending; webhook or a later return visit will retry
    if result['paid']:
        expected = PaystackService.to_minor(txn.order.total_amount)
        if result['amount_minor'] == expected and result['currency'] == MARKET['currency_code']:
            txn.status = 'completed'
            txn.mpesa_receipt_number = str(result['paystack_id'])[:50]
            txn.order.status = 'paid'
        else:
            txn.status = 'failed'
            txn.result_desc = 'Amount or currency mismatch'
    elif result['state'] in ('failed', 'abandoned', 'reversed'):
        txn.status = 'failed'
        txn.result_desc = (result['gateway_response'] or result['state'])[:200]
    db.session.commit()


@app.route('/paystack/callback')
def paystack_callback():
    ref = request.args.get('reference') or request.args.get('trxref')
    txn = Transaction.query.filter_by(checkout_request_id=ref).first() if ref else None
    if not txn:
        flash('We could not find that payment.', 'error')
        return redirect(url_for('order_history'))
    _settle_paystack(txn)
    return redirect(url_for('payment_status', order_id=txn.order_id))


@app.route('/paystack/webhook', methods=['POST'])
def paystack_webhook():
    if not paystack.valid_signature(request.get_data(), request.headers.get('X-Paystack-Signature')):
        return '', 401
    event = request.get_json(silent=True) or {}
    if event.get('event') == 'charge.success':
        ref = (event.get('data') or {}).get('reference')
        txn = Transaction.query.filter_by(checkout_request_id=ref).first() if ref else None
        if txn:
            _settle_paystack(txn)
    return '', 200


# ── Stripe (United States, UAE) ─────────────────────────────────────────────

@app.route('/pay-with-stripe/<int:order_id>')
@login_required
def pay_with_stripe(order_id):
    order = Order.query.get_or_404(order_id)
    if order.user_id != current_user.id:
        flash('Unauthorized', 'error')
        return redirect(url_for('order_history'))
    if order.status == 'paid':
        flash('Order already paid', 'info')
        return redirect(url_for('order_history'))
    result = stripe_pay.create_checkout_session(
        email=current_user.email, amount=order.total_amount,
        order_id=order.id, description=f'KairuAI order #{order.id}')
    if not result['success']:
        flash(f"Could not start payment: {result['message']}", 'error')
        return redirect(url_for('order_history'))
    db.session.add(Transaction(order_id=order.id, checkout_request_id=result['session_id'],
                               phone_number=(current_user.phone or 'n/a')[:15],
                               amount=order.total_amount, status='pending'))
    db.session.commit()
    return redirect(result['url'])


def _settle_stripe(txn):
    """Verify a Stripe Checkout payment server-side and update the order. Safe to call repeatedly."""
    if txn.status == 'completed':
        return
    result = stripe_pay.retrieve_session(txn.checkout_request_id)
    if not result['success']:
        return  # leave pending; the webhook or a later visit will retry
    if result['paid']:
        expected = StripeService.to_minor(txn.order.total_amount)
        if (result['amount_total'] == expected
                and (result['currency'] or '').lower() == MARKET['currency_code'].lower()):
            txn.status = 'completed'
            txn.mpesa_receipt_number = (result['payment_intent'] or txn.checkout_request_id)[:50]
            txn.order.status = 'paid'
        else:
            txn.status = 'failed'
            txn.result_desc = 'Amount or currency mismatch'
    elif result['expired']:
        txn.status = 'failed'
        txn.result_desc = 'Checkout session expired'
    db.session.commit()


@app.route('/stripe/success')
def stripe_success():
    session_id = request.args.get('session_id')
    txn = Transaction.query.filter_by(checkout_request_id=session_id).first() if session_id else None
    if not txn:
        flash('We could not find that payment.', 'error')
        return redirect(url_for('order_history'))
    _settle_stripe(txn)
    return redirect(url_for('payment_status', order_id=txn.order_id))


@app.route('/stripe/webhook', methods=['POST'])
def stripe_webhook():
    if not stripe_pay.valid_signature(request.get_data(), request.headers.get('Stripe-Signature')):
        return '', 400
    event = request.get_json(silent=True) or {}
    if event.get('type') in ('checkout.session.completed', 'checkout.session.async_payment_succeeded'):
        sid = ((event.get('data') or {}).get('object') or {}).get('id')
        txn = Transaction.query.filter_by(checkout_request_id=sid).first() if sid else None
        if txn:
            _settle_stripe(txn)
    return '', 200


@app.route('/mpesa/callback', methods=['POST'])
def mpesa_callback():
    try:
        data = request.get_json()
        cb = data.get('Body', {}).get('stkCallback', {})
        result_code = cb.get('ResultCode')
        crid = cb.get('CheckoutRequestID')
        txn = Transaction.query.filter_by(checkout_request_id=crid).first()
        if not txn:
            return jsonify({'ResultCode': 0, 'ResultDesc': 'Success'})
        if result_code == 0:
            items = cb.get('CallbackMetadata', {}).get('Item', [])
            receipt = next((i['Value'] for i in items if i['Name'] == 'MpesaReceiptNumber'), None)
            txn.status = 'completed'
            txn.mpesa_receipt_number = receipt
            txn.order.status = 'paid'
        else:
            txn.status = 'failed'
            txn.result_desc = cb.get('ResultDesc', '')
        db.session.commit()
        return jsonify({'ResultCode': 0, 'ResultDesc': 'Success'})
    except Exception as e:
        return jsonify({'ResultCode': 1, 'ResultDesc': str(e)})


@app.route('/payment-status/<int:order_id>')
@login_required
def payment_status(order_id):
    order = Order.query.get_or_404(order_id)
    if order.user_id != current_user.id:
        flash('Unauthorized', 'error')
        return redirect(url_for('order_history'))
    txn = Transaction.query.filter_by(order_id=order.id).order_by(Transaction.id.desc()).first()
    return render_template('payment_status.html', order=order, transaction=txn)


@app.route('/api/check-payment/<int:order_id>')
@login_required
def check_payment_status(order_id):
    order = Order.query.get_or_404(order_id)
    if order.user_id != current_user.id:
        return jsonify({'error': 'Unauthorized'}), 403
    txn = Transaction.query.filter_by(order_id=order.id).order_by(Transaction.id.desc()).first()
    return jsonify({'order_status': order.status,
                    'transaction_status': txn.status if txn else None,
                    'mpesa_receipt': txn.mpesa_receipt_number if txn else None})


@app.route('/test-claude')
def test_claude_connection():
    if not claude_client:
        return "❌ Claude not initialized."
    try:
        r = claude_client.messages.create(model="claude-sonnet-4-20250514", max_tokens=100,
                                          messages=[{"role": "user", "content": "Say hello!"}])
        return f"✅ Claude works: {r.content[0].text}"
    except Exception as e:
        return f"❌ {str(e)}"


@app.route('/admin/cloudinary-images')
@admin_required
def cloudinary_images():
    try:
        import cloudinary.api
        result = cloudinary.api.resources(
            type='upload',
            prefix='tradioai_products',
            max_results=100
        )
        resources = result.get('resources', [])
        images = [{'url': r['secure_url'], 'name': r['public_id'].split('/')[-1]} for r in resources]
        html = '''
        <html><head><title>Cloudinary Images</title>
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <style>
            body{font-family:Arial,sans-serif;padding:16px;background:#f4f4f4}
            h2{color:#667eea}
            .grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:12px;margin-top:16px}
            .card{background:white;border-radius:8px;overflow:hidden;box-shadow:0 2px 6px rgba(0,0,0,0.1)}
            .card img{width:100%;height:120px;object-fit:cover}
            .card-body{padding:8px}
            .card-body input{width:100%;font-size:10px;border:1px solid #ddd;border-radius:4px;padding:4px;box-sizing:border-box}
            .copy-btn{margin-top:4px;width:100%;background:#667eea;color:white;border:none;border-radius:4px;padding:5px;cursor:pointer;font-size:11px}
            .copy-btn:active{background:#28a745}
            p{color:#333}
        </style></head><body>
        <h2>🖼️ Cloudinary Images</h2>
        <p>Found <strong>''' + str(len(images)) + '''</strong> images. Tap Copy URL then paste in admin panel.</p>
        <div class="grid">
        '''
        for img in images:
            html += f'''
            <div class="card">
                <img src="{img['url']}" loading="lazy" onerror="this.src='https://placehold.co/160x120?text=Error'">
                <div class="card-body">
                    <input type="text" value="{img['url']}" readonly onclick="this.select()">
                    <button class="copy-btn" onclick="copyURL(this,'{img['url']}')">📋 Copy URL</button>
                </div>
            </div>'''
        html += '''
        </div>
        <script>
        function copyURL(btn,url){
            navigator.clipboard.writeText(url).then(()=>{
                btn.textContent="✅ Copied!";
                btn.style.background="#28a745";
                setTimeout(()=>{btn.textContent="📋 Copy URL";btn.style.background="#667eea"},2000);
            }).catch(()=>{
                var el=btn.previousElementSibling;el.select();document.execCommand("copy");
                btn.textContent="✅ Copied!";
                setTimeout(()=>btn.textContent="📋 Copy URL",2000);
            });
        }
        </script>
        </body></html>'''
        return html
    except Exception as e:
        return f"❌ Error fetching images: {str(e)}"



@app.route('/favicon.ico')
def favicon():
    return '', 204


@app.errorhandler(404)
def not_found_error(error):
    return render_template('404.html'), 404


@app.errorhandler(500)
def internal_error(error):
    db.session.rollback()
    return render_template('500.html'), 500 

# ── Database initialisation & seeding ───────────────────────────────────────

def init_db():
    db.create_all()
    if not Category.query.first():
        categories_data = [
            {'name': 'Construction Materials', 'description': 'Cement, iron sheets, and building supplies'},
            {'name': 'Fresh Produce',           'description': 'Fruits, grains, and fresh food items'},
            {'name': 'Fashion & Cosmetics',     'description': 'Clothing, footwear, and beauty products'},
            {'name': 'Electronics',             'description': 'Smartphones, chargers, and accessories'},
            {'name': 'Cars & Spare Parts',      'description': 'Vehicles and automotive parts'},
            {'name': 'Duka',                    'description': 'Fast-moving everyday shop items — soaps, sugar, rice, cigarettes & more'},
            {'name': 'Interior decor & furniture', 'description': 'Home and office furniture, decor, and furnishings'},
            {'name': 'Agro Products',              'description': 'Agricultural produce, seeds, fertilizers, and farm supplies'},
        ]
        for c in categories_data:
            db.session.add(Category(**c))
        db.session.commit()
        print(f"✅ DB seeded: {len(categories_data)} categories")
    else:
        if not Category.query.filter_by(name='Duka').first():
            db.session.add(Category(
                name='Duka',
                description='Fast-moving everyday shop items — soaps, sugar, rice, cigarettes & more'
            ))
            db.session.commit()
            print("✅ Duka category added to existing database.")
        else:
            print("ℹ️  Duka category already exists — no action needed.")

        if not Category.query.filter_by(name='Interior decor & furniture').first():
            db.session.add(Category(
                name='Interior decor & furniture',
                description='Home and office furniture, decor, and furnishings'
            ))
            db.session.commit()
            print("✅ Interior decor & furniture category added.")
        else:
            print("ℹ️  Interior decor & furniture already exists — no action needed.")

        if not Category.query.filter_by(name='Agro Products').first():
            db.session.add(Category(
                name='Agro Products',
                description='Agricultural produce, seeds, fertilizers, and farm supplies'
            ))
            db.session.commit()
            print("✅ Agro Products category added.")
        else:
            print("ℹ️  Agro Products already exists — no action needed.")


with app.app_context():
    try:
        init_db()
        print("✅ Database initialised successfully.")
    except Exception as e:
        print(f"⚠️ Startup DB init failed: {e}")


if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)
