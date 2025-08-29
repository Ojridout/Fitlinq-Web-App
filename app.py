from flask import Flask, render_template, request, redirect, url_for, flash, session, send_from_directory
from flask_sqlalchemy import SQLAlchemy
from itsdangerous import URLSafeTimedSerializer, SignatureExpired, BadSignature
from datetime import datetime, timedelta
from flask_mail import Mail, Message
import os
import re
import uuid
import json
import requests
from google.oauth2 import id_token
from google_auth_oauthlib.flow import Flow
from google.auth.transport import requests as google_requests
import stripe


app = Flask(__name__)
app.secret_key = 'your-secret-key-here'

# --- File Upload Config ---
UPLOAD_FOLDER = os.path.join('static', 'uploads')
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

# --- Mail Config ---
app.config['MAIL_SERVER'] = 'smtp.gmail.com'
app.config['MAIL_PORT'] = 587
app.config['MAIL_USE_TLS'] = True
app.config['MAIL_USERNAME'] = 'fitlinqofficial@gmail.com'
app.config['MAIL_PASSWORD'] = 'cjmhklwaxstrfghw'
app.config['MAIL_DEFAULT_SENDER'] = 'your_email@gmail.com'
mail = Mail(app)

# --- Database Config ---
app.config['SQLALCHEMY_DATABASE_URI'] = 'postgresql://linqmate:Linqmate2025!@localhost/linqmate_db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db = SQLAlchemy(app)
serializer = URLSafeTimedSerializer(app.secret_key)

# --- Google OAuth Config ---
GOOGLE_CLIENT_SECRETS_FILE = "client_secret.json"
os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"  # Remove in production!

stripe.api_key = 'sk_test_51Ruu8uJM8paQ6WdPLR4BygL5YvwPiYeZy5G09laPW1fpOakJQ07pBUcrsCUq4NQvo6Aw21XwwTaS5xsGh1QJuqgR00ZggKaajq'

# --- Models ---
class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String, nullable=False)
    email = db.Column(db.String, unique=True, nullable=False)
    plan = db.Column(db.String, nullable=False)
    created_at = db.Column(db.String, nullable=False)
    slug = db.Column(db.String, unique=True, nullable=False)
    profile_image_url = db.Column(db.String)
    background_choice = db.Column(db.String)
    bio = db.Column(db.Text)
    stripe_subscription_id = db.Column(db.String)
    is_active = db.Column(db.Boolean, default=True)  # <-- NEW FIELD

    social_links = db.relationship('SocialLink', backref='user', cascade="all, delete")
    photos = db.relationship('PhotoLibrary', backref='user', cascade="all, delete")


class SocialLink(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    url = db.Column(db.String, nullable=False)
    platform_name = db.Column(db.String)

class PhotoLibrary(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    image_url = db.Column(db.String, nullable=False)

with app.app_context():
    db.create_all()


# --- Helper Functions ---
def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in {'png', 'jpg', 'jpeg'}

# --- Routes ---
@app.route('/')
def home():
    return render_template('home.html')

@app.route('/login')
def login():
    flow = Flow.from_client_secrets_file(
        GOOGLE_CLIENT_SECRETS_FILE,
        scopes=[
            'https://www.googleapis.com/auth/userinfo.email',
            'https://www.googleapis.com/auth/userinfo.profile',
            'openid'
        ],
        redirect_uri=url_for('callback', _external=True)
    )

    authorization_url, state = flow.authorization_url()
    session['state'] = state
    return redirect(authorization_url)

@app.route('/callback')
def callback():
    # Check state token to prevent CSRF
    if session.get('state') != request.args.get('state'):
        flash("State does not match!", "error")
        return redirect(url_for('home'))

    # Build OAuth flow again using client secrets
    flow = Flow.from_client_secrets_file(
        GOOGLE_CLIENT_SECRETS_FILE,
        scopes=[
            'https://www.googleapis.com/auth/userinfo.email',
            'https://www.googleapis.com/auth/userinfo.profile',
            'openid'
        ],
        redirect_uri=url_for('callback', _external=True)
    )

    try:
        flow.fetch_token(authorization_response=request.url)
    except Exception as e:
        flash(f"Error fetching token: {str(e)}", "error")
        return redirect(url_for('home'))

    # Verify ID token
    credentials = flow.credentials
    token_request = google_requests.Request()

    try:
        id_info = id_token.verify_oauth2_token(
            credentials._id_token,
            token_request,
            flow.client_config['client_id']
        )
    except ValueError:
        flash("Invalid token.", "error")
        return redirect(url_for('home'))

    # Extract user info
    email = id_info.get("email")
    name = id_info.get("name", "User")

    if not email:
        flash("Could not retrieve your email from Google.", "error")
        return redirect(url_for('home'))

    # Check if user already exists
    user = User.query.filter_by(email=email).first()
    signup_plan = session.pop('signup_plan', None)  # 'Trial', 'Standard', or None

    if user:
        # If they were trying to sign up but the account already exists
        if signup_plan:
            flash("An account with this email already exists. Please log in instead.", "error")
            return redirect(url_for('home'))
        else:
            # Successful login
            session['user_email'] = email
            flash(f'Logged in as {name}', 'success')
            return redirect(url_for('dashboard'))
    else:
        # New user
        if not signup_plan:
            flash("No account found with this email. Please sign up first.", "error")
            return redirect(url_for('home'))

        # Assign a unique slug
        slug = uuid.uuid4().hex[:8]
        while User.query.filter_by(slug=slug).first():
            slug = uuid.uuid4().hex[:8]

        # Set plan
        plan_to_set = 'Pending' if signup_plan == 'Standard' else 'Trial'

        # Create new user
        user = User(
            name=name,
            email=email,
            plan=plan_to_set,
            created_at=datetime.utcnow().isoformat(),
            slug=slug
        )
        db.session.add(user)
        db.session.commit()

        session['user_email'] = email

        if plan_to_set == 'Pending':
            flash('Please complete your payment to activate your account.', 'warning')
            return redirect(url_for('payment_page'))

        flash(f'Signed up and logged in as {name}', 'success')
        return redirect(url_for('dashboard'))
    
# --- Helper to send emails ---
def send_trial_expired_email(user):
    try:
        msg = Message(
            subject="Your FitLinq Trial Has Ended",
            recipients=[user.email],
            body=f"""Hi {user.name},

Your 14-day free trial for FitLinq has expired. 
To continue using your account and keep your profile active, please upgrade to our Standard Plan.

Upgrade here: {url_for('payment_page', _external=True)}

Thanks,
The FitLinq Team"""
        )
        mail.send(msg)
    except Exception as e:
        app.logger.error(f"Error sending trial expired email to {user.email}: {e}")


@app.route('/signup_trial')
def signup_trial():
    session['signup_plan'] = 'Trial'
    return redirect(url_for('login'))

@app.route('/signup_paid')
def signup_paid():
    session['signup_plan'] = 'Standard'
    return redirect(url_for('login'))



@app.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out.', 'info')
    return redirect(url_for('home'))

# --- Dashboard Route Modification ---
@app.route('/dashboard')
def dashboard():
    if 'user_email' not in session:
        flash('Please log in first.', 'error')
        return redirect(url_for('login'))

    user = User.query.filter_by(email=session['user_email']).first()
    if not user:
        flash('User not found.', 'error')
        return redirect(url_for('login'))

    # Block access if payment pending
    if user.plan == 'Pending':
        flash('Please complete your payment to activate your account.', 'warning')
        return redirect(url_for('payment_page'))

    # Trial expiration check
    if 'trial' in user.plan.lower():
        created_at = datetime.fromisoformat(user.created_at)
        if datetime.utcnow() > created_at + timedelta(days=14):
            user.plan = 'Pending'
            user.is_active = False  # deactivate profile
            db.session.commit()
            send_trial_expired_email(user)  # send expiration email

            session['upgrade_email'] = user.email
            flash('Your free trial has expired. Please upgrade to continue.', 'warning')
            return redirect(url_for('payment_page'))

    return render_template('dashboard.html', user=user)

@app.route('/payment')
def payment_page():
    if 'user_email' not in session:
        return redirect(url_for('login'))

    user = User.query.filter_by(email=session['user_email']).first()
    if not user or user.plan != 'Pending':
        return redirect(url_for('dashboard'))

    checkout_session = stripe.checkout.Session.create(
        payment_method_types=['card'],
        line_items=[{
            'price_data': {
                'currency': 'gbp',
                'product_data': {
                    'name': 'LinkMate Standard Plan',
                },
                'unit_amount': 799,
                'recurring': {'interval': 'month'},
            },
            'quantity': 1,
        }],
        mode='subscription',
        success_url=url_for('payment_success', _external=True) + '?session_id={CHECKOUT_SESSION_ID}',
        cancel_url=url_for('payment_page', _external=True),
        customer_email=user.email
    )


    return redirect(checkout_session.url, code=303)

@app.route('/create-checkout-session', methods=['POST'])
def create_checkout_session():
    if 'user_email' not in session:
        return redirect(url_for('login'))

    user = User.query.filter_by(email=session['user_email']).first()
    if not user or user.plan != 'Pending':
        return redirect(url_for('dashboard'))

    checkout_session = stripe.checkout.Session.create(
        payment_method_types=['card'],
        line_items=[{
            'price_data': {
                'currency': 'gbp',
                'product_data': {
                    'name': 'LinkMate Standard Plan',
                },
                'unit_amount': 799,
                'recurring': {'interval': 'month'},
            },
            'quantity': 1,
        }],
        mode='subscription',
        success_url=url_for('payment_success', _external=True) + '?session_id={CHECKOUT_SESSION_ID}',
        cancel_url=url_for('payment_page', _external=True),
        customer_email=user.email
    )


    return redirect(checkout_session.url, code=303)

@app.route('/payment-success')
def payment_success():
    session_id = request.args.get('session_id')
    if not session_id:
        flash("Missing session ID.", "error")
        return redirect(url_for('dashboard'))

    checkout_session = stripe.checkout.Session.retrieve(session_id)
    subscription_id = checkout_session.get('subscription')

    email = session.get('upgrade_email') or session.get('user_email')
    if not email:
        flash("Login required to activate your account.", "error")
        return redirect(url_for('login'))

    user = User.query.filter_by(email=email).first()
    if not user:
        flash("User not found.", "error")
        return redirect(url_for('home'))

    if user.plan == 'Pending':
        user.plan = 'Standard'
        user.stripe_subscription_id = subscription_id
        user.is_active = True  # ✅ Reactivate public profile
        db.session.commit()

    session['user_email'] = email
    session.pop('upgrade_email', None)

    flash('Payment successful! Your account is now active.', 'success')
    return redirect(url_for('dashboard'))

@app.route('/upgrade')
def upgrade_plan():
    email = session.get('upgrade_email') or session.get('user_email')
    if not email:
        flash('No user to upgrade.', 'error')
        return redirect(url_for('login'))

    user = User.query.filter_by(email=email).first()
    if not user:
        flash('User not found.', 'error')
        return redirect(url_for('login'))

    try:
        checkout_session = stripe.checkout.Session.create(
            payment_method_types=['card'],
            mode='subscription',
            line_items=[{
                'price': 'price_1RuutBJM8paQ6WdP96IdM62s',  # Replace with your actual price ID
                'quantity': 1,
            }],
            customer_email=user.email,
            success_url=url_for('payment_success', _external=True) + '?session_id={CHECKOUT_SESSION_ID}',
            cancel_url=url_for('dashboard', _external=True),
        )

        user.plan = 'Pending'
        db.session.commit()

        return redirect(checkout_session.url)

    except Exception as e:
        flash(f"Stripe error: {str(e)}", "error")
        return redirect(url_for('dashboard'))
    
@app.route('/deactivate_account', methods=['POST'])
def deactivate_account():
    if 'user_email' not in session:
        flash('Please log in first.', 'error')
        return redirect(url_for('login'))

    user = User.query.filter_by(email=session['user_email']).first()
    if not user:
        flash('User not found.', 'error')
        return redirect(url_for('login'))

    # Cancel Stripe subscription if exists
    if user.stripe_subscription_id:
        try:
            stripe.Subscription.delete(user.stripe_subscription_id)
        except Exception as e:
            flash(f"Error cancelling subscription: {str(e)}", 'error')
            return redirect(url_for('dashboard'))

    # Delete user account
    db.session.delete(user)
    db.session.commit()

    session.clear()
    flash('Your account has been deactivated and subscription cancelled.', 'success')
    return redirect(url_for('home'))



@app.route('/uploads/<filename>')
def uploaded_file(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)

@app.route('/edit-profile', methods=['GET', 'POST'])
def edit_profile():
    if 'user_email' not in session:
        return redirect(url_for('login'))

    user = User.query.filter_by(email=session['user_email']).first()
    if not user:
        flash("User not found.", "danger")
        return redirect(url_for('login'))

    background_options = [
        ["Sunset Gym Vibes", "https://images.stockcake.com/public/e/c/c/eccb4a5a-b244-44fe-a370-1b4258aecdd2_large/sunset-gym-scene-stockcake.jpg"],
        ["Weight Room", "https://fifthgym.co.uk/wp-content/uploads/2024/05/DSC03156-Enhanced-NR.jpg"],
        ["Runner’s Morning", "https://media.istockphoto.com/id/1334658317/photo/adult-male-runner-in-park-at-autumn-sunrise.jpg?s=612x612&w=0&k=20&c=wJqpauyinKdypn5kj7uepHq5osjrVVx6b4V8HSWFrW4="],
        ["Yoga Serenity", "https://images.squarespace-cdn.com/content/v1/5d9ce5cedcd2f76155506ff4/1571846524077-X2VZ6HZJ6RC6H8LV8ST3/woman-doing-yoga-at-sunset.jpg?format=1500w"],
        ["Cycling Energy", "https://images.immediate.co.uk/production/volatile/sites/30/2023/12/Two-cyclists-4e8c219.jpg?quality=90&fit=700,466"]
    ]
    background_urls = [opt[1] for opt in background_options]

    if request.method == 'POST':
        user.name = request.form['name'].strip()
        user.bio = request.form.get('bio', '').strip()

        if len(user.bio.split()) > 50:
            flash("Bio must be 50 words or fewer.", "danger")
            return redirect(url_for('edit_profile'))

        bg_choice = request.form.get('background_image_url')
        custom_bg_url = request.form.get('custom_bg_url', '').strip()
        user.background_choice = custom_bg_url if bg_choice == 'custom' and custom_bg_url else bg_choice if bg_choice in background_urls else None

        file = request.files.get('profile_image')
        if file and allowed_file(file.filename):
            filename = f"{uuid.uuid4().hex}.{file.filename.rsplit('.', 1)[1].lower()}"
            filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
            file.save(filepath)
            user.profile_image_url = url_for('uploaded_file', filename=filename)

        PhotoLibrary.query.filter_by(user_id=user.id)
        for file in request.files.getlist('photo_library'):
            if file and allowed_file(file.filename):
                filename = f"{uuid.uuid4().hex}.{file.filename.rsplit('.', 1)[1].lower()}"
                filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
                file.save(filepath)
                db.session.add(PhotoLibrary(user_id=user.id, image_url=url_for('uploaded_file', filename=filename)))

        SocialLink.query.filter_by(user_id=user.id).delete()
        for name, link in zip(request.form.getlist('platform_name'), request.form.getlist('url')):
            if link.strip():
                db.session.add(SocialLink(user_id=user.id, platform_name=name.strip(), url=link.strip()))

        db.session.commit()
        flash('Profile updated.', 'success')
        return redirect(url_for('dashboard'))

    return render_template('edit_profile.html', user=user, social_links=user.social_links, library_images=user.photos, background_options=background_options, user_background_choice=user.background_choice)

@app.route('/delete-photo/<int:photo_id>', methods=['POST'])
def delete_photo(photo_id):
    if 'user_email' not in session:
        return redirect(url_for('login'))

    user = User.query.filter_by(email=session['user_email']).first()
    photo = PhotoLibrary.query.filter_by(id=photo_id, user_id=user.id).first()
    if photo:
        db.session.delete(photo)
        db.session.commit()
    return redirect(url_for('edit_profile'))

# --- Public Profile Route Modification ---
@app.route('/profile/<slug>')
def view_profile(slug):
    user = User.query.filter_by(slug=slug).first()
    if not user or not user.is_active:  # block inactive accounts
        flash('This profile is currently unavailable.', 'error')
        return redirect(url_for('home'))

    return render_template('public_profile.html', user=user, social_links=user.social_links, library_images=user.photos)

@app.route('/profile/<slug>/gallery')
def user_gallery(slug):
    user = User.query.filter_by(slug=slug).first()
    if not user:
        flash('User not found.', 'error')
        return redirect(url_for('home'))

    return render_template('gallery.html', user=user, library_images=user.photos)

# --- Run App ---
if __name__ == '__main__':
    app.run(debug=True)
