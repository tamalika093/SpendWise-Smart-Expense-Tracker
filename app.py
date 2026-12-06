import os
import re
import math
from calendar import monthrange
from datetime import date, timedelta
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session
)

from flask_wtf.csrf import CSRFProtect

from database import (
    initialize_database,
    backup_database,
    register_user,
    get_user_by_email,
    verify_user,
    add_transaction,
    get_user_transactions,
    get_transaction_by_id,
    update_transaction,
    delete_transaction,
    get_transaction_summary,
    get_expense_breakdown,
    save_user_budget,
    delete_user_budget,
    get_user_budget_overview,
    save_salary_plan,
    get_salary_plan,
    add_financial_obligation,
    get_user_obligations,
    mark_financial_obligation_paid,
    delete_financial_obligation,
    create_savings_goal,
    get_user_savings_goals,
    add_savings_contribution,
    delete_savings_goal,
    create_loan_plan,
    get_user_loan_plans,
    delete_loan_plan,
    create_recurring_payment,
    get_user_recurring_payments,
    get_user_recurring_payment_history,
    record_recurring_payment,
    set_recurring_payment_active,
    delete_recurring_payment
)


app = Flask(__name__, instance_relative_config=True)

secret_key = os.environ.get("SECRET_KEY")

if not secret_key:
    raise RuntimeError("SECRET_KEY environment variable is not configured.")

app.config["SECRET_KEY"] = secret_key

app.config["DATABASE"] = os.path.join(
    app.instance_path,
    "spendwise.db"
)

app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024

# Session expires after 30 minutes of inactivity.
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(minutes=30)

# Refresh the expiration while the user remains active.
app.config["SESSION_REFRESH_EACH_REQUEST"] = True

# Enable HTTPS-only cookies in production.
app.config["SESSION_COOKIE_SECURE"] = (
    os.environ.get("APP_ENV") == "production"
)

csrf = CSRFProtect(app)

limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=[],
    storage_uri="memory://"
)


with app.app_context():
    initialize_database()


# TRANSACTION CATEGORIES

CATEGORIES = [
    "Food",
    "Travel",
    "Shopping",
    "Education",
    "Salary",
    "Other"
]

# Categories that can have monthly spending budgets.
# Salary is excluded because it is an income category.
BUDGET_CATEGORIES = [
    category for category in CATEGORIES
    if category != "Salary"
]


def get_current_month_range():
    """Return the first day of this month and the first day of next month."""

    today = date.today()

    month_start = date(today.year, today.month, 1)

    if today.month == 12:
        next_month_start = date(today.year + 1, 1, 1)
    else:
        next_month_start = date(today.year, today.month + 1, 1)

    return (
        month_start.isoformat(),
        next_month_start.isoformat()
    )


def build_safe_to_spend_overview(user_id):
    today = date.today()

    summary = get_transaction_summary(user_id)
    salary_plan = get_salary_plan(user_id)
    all_obligations = get_user_obligations(user_id)

    current_balance = float(summary["balance"])

    if salary_plan is None:
        return {
            "configured": False,
            "current_balance": current_balance,
            "monthly_salary": 0,
            "next_payday": None,
            "savings_reserve": 0,
            "obligations_total": 0,
            "projected_balance": current_balance,
            "safe_to_spend": 0,
            "daily_allowance": 0,
            "days_remaining": 0,
            "due_obligations": [],
            "all_obligations": all_obligations
        }

    next_payday = date.fromisoformat(
        salary_plan["next_payday"]
    )

    # Include overdue unpaid obligations as well as those
    # due between today and the next payday.
    due_obligations = [
        item for item in all_obligations
        if not item["is_paid"]
        and date.fromisoformat(item["due_date"]) <= next_payday
    ]

    obligations_total = sum(
        float(item["amount"])
        for item in due_obligations
    )

    savings_reserve = float(
        salary_plan["savings_reserve"]
    )

    projected_balance = (
        current_balance - obligations_total
    )

    safe_to_spend = max(
        0,
        projected_balance - savings_reserve
    )

    days_remaining = max(
        1,
        (next_payday - today).days + 1
    )

    daily_allowance = (
        safe_to_spend / days_remaining
    )

    return {
        "configured": True,
        "current_balance": current_balance,
        "monthly_salary": float(salary_plan["monthly_salary"]),
        "next_payday": next_payday,
        "savings_reserve": savings_reserve,
        "obligations_total": obligations_total,
        "projected_balance": projected_balance,
        "safe_to_spend": safe_to_spend,
        "daily_allowance": daily_allowance,
        "days_remaining": days_remaining,
        "due_obligations": due_obligations,
        "all_obligations": all_obligations
    }


def calculate_next_recurring_due_date(current_due_date, frequency):
    """Calculate the next scheduled date without losing month-end dates."""

    if frequency == "weekly":
        return current_due_date + timedelta(days=7)

    months_to_add = {
        "monthly": 1,
        "quarterly": 3,
        "yearly": 12
    }.get(frequency)

    if months_to_add is None:
        raise ValueError("Invalid recurring payment frequency.")

    was_month_end = (
        current_due_date.day
        == monthrange(
            current_due_date.year,
            current_due_date.month
        )[1]
    )

    next_date = add_months_to_date(
        current_due_date,
        months_to_add
    )

    # Preserve end-of-month schedules, e.g. Jan 31 -> Feb 28 -> Mar 31.
    if was_month_end:
        next_date = date(
            next_date.year,
            next_date.month,
            monthrange(next_date.year, next_date.month)[1]
        )

    return next_date


def build_recurring_payment_overview(user_id):
    today = date.today()

    payments = get_user_recurring_payments(user_id)
    history = get_user_recurring_payment_history(user_id)

    overview = []

    for payment in payments:
        item = dict(payment)

        due_date = date.fromisoformat(
            payment["next_due_date"]
        )

        days_until_due = (due_date - today).days

        if not payment["is_active"]:
            status = "paused"
        elif days_until_due < 0:
            status = "overdue"
        elif days_until_due == 0:
            status = "due_today"
        elif days_until_due <= payment["reminder_days"]:
            status = "upcoming"
        else:
            status = "scheduled"

        item["due_date_object"] = due_date
        item["days_until_due"] = days_until_due
        item["status"] = status

        overview.append(item)

    active_payments = [
        item for item in overview
        if item["is_active"]
    ]

    attention_payments = [
        item for item in active_payments
        if item["status"] in (
            "overdue",
            "due_today",
            "upcoming"
        )
    ]

    overdue_count = sum(
        1 for item in active_payments
        if item["status"] == "overdue"
    )

    due_today_count = sum(
        1 for item in active_payments
        if item["status"] == "due_today"
    )

    upcoming_count = sum(
        1 for item in active_payments
        if item["status"] == "upcoming"
    )

    attention_total = sum(
        float(item["amount"])
        for item in attention_payments
    )

    return {
        "payments": overview,
        "history": history,
        "active_count": len(active_payments),
        "paused_count": len(overview) - len(active_payments),
        "overdue_count": overdue_count,
        "due_today_count": due_today_count,
        "upcoming_count": upcoming_count,
        "attention_count": len(attention_payments),
        "attention_total": attention_total,
        "attention_payments": attention_payments[:5]
    }

def build_savings_goal_overview(user_id):
    today = date.today()
    goals = get_user_savings_goals(user_id)

    overview = []

    for goal in goals:
        target = float(goal["target_amount"])
        saved = float(goal["saved_amount"])

        remaining = max(target - saved, 0)

        target_date = date.fromisoformat(
            goal["target_date"]
        )

        days_remaining = max(
            (target_date - today).days,
            0
        )

        if target_date < today and remaining > 0:
            months_remaining = 0
        else:
            months_remaining = (
                (target_date.year - today.year) * 12
                + target_date.month - today.month
                + (1 if target_date.day >= today.day else 0)
            )

            months_remaining = max(months_remaining, 1)

        monthly_needed = (
            remaining / months_remaining
            if months_remaining > 0
            else remaining
        )

        percentage = (
            min((saved / target) * 100, 100)
            if target > 0
            else 0
        )

        if remaining <= 0:
            status = "completed"
        elif target_date < today:
            status = "overdue"
        else:
            status = "active"

        overview.append({
            "id": goal["id"],
            "name": goal["name"],
            "target_amount": target,
            "saved_amount": saved,
            "remaining": remaining,
            "target_date": target_date,
            "days_remaining": days_remaining,
            "months_remaining": months_remaining,
            "monthly_needed": monthly_needed,
            "percentage": percentage,
            "progress_width": percentage,
            "status": status
        })

    return overview

def simulate_loan_payoff(principal, annual_rate, monthly_payment):
    """
    Estimate payoff duration and interest using monthly
    amortization. Returns None if the payment cannot repay
    the loan or the projection exceeds 100 years.
    """

    if principal <= 0 or monthly_payment <= 0:
        return None

    monthly_rate = annual_rate / 1200

    balance = principal
    total_interest = 0
    months = 0

    while balance > 0.01 and months < 1200:

        interest = balance * monthly_rate

        # The payment must cover the monthly interest.
        if monthly_payment <= interest:
            return None

        principal_payment = monthly_payment - interest

        if principal_payment >= balance:
            total_interest += interest
            balance = 0
        else:
            balance -= principal_payment
            total_interest += interest

        months += 1

    if balance > 0.01:
        return None

    return {
        "months": months,
        "total_interest": total_interest,
        "total_paid": principal + total_interest
    }


def add_months_to_date(original_date, months):
    month_index = (
        original_date.month - 1 + months
    )

    year = original_date.year + month_index // 12
    month = month_index % 12 + 1

    day = min(
        original_date.day,
        monthrange(year, month)[1]
    )

    return date(year, month, day)


def build_loan_freedom_overview(user_id):
    loans = get_user_loan_plans(user_id)

    overview = []

    for loan in loans:
        principal = float(
            loan["outstanding_principal"]
        )

        annual_rate = float(
            loan["annual_interest_rate"]
        )

        emi = float(loan["monthly_emi"])

        extra = float(
            loan["extra_monthly_payment"]
        )

        regular_projection = simulate_loan_payoff(
            principal,
            annual_rate,
            emi
        )

        accelerated_projection = simulate_loan_payoff(
            principal,
            annual_rate,
            emi + extra
        )

        if regular_projection:
            regular_months = regular_projection["months"]
            regular_interest = regular_projection["total_interest"]
        else:
            regular_months = None
            regular_interest = None

        if accelerated_projection:
            accelerated_months = accelerated_projection["months"]
            accelerated_interest = accelerated_projection["total_interest"]
        else:
            accelerated_months = None
            accelerated_interest = None

        months_saved = None
        interest_saved = None
        payoff_date = None

        if accelerated_projection:
            next_due_date = date.fromisoformat(
                loan["next_due_date"]
            )

            payoff_date = add_months_to_date(
                next_due_date,
                accelerated_months - 1
            )

            if regular_projection:
                months_saved = max(
                    regular_months - accelerated_months,
                    0
                )

                interest_saved = max(
                    regular_interest - accelerated_interest,
                    0
                )

        overview.append({
            "id": loan["id"],
            "loan_name": loan["loan_name"],
            "lender": loan["lender"],
            "principal": principal,
            "annual_interest_rate": annual_rate,
            "monthly_emi": emi,
            "extra_monthly_payment": extra,
            "total_monthly_payment": emi + extra,
            "next_due_date": date.fromisoformat(
                loan["next_due_date"]
            ),
            "regular_months": regular_months,
            "regular_interest": regular_interest,
            "accelerated_months": accelerated_months,
            "accelerated_interest": accelerated_interest,
            "months_saved": months_saved,
            "interest_saved": interest_saved,
            "payoff_date": payoff_date
        })

    return overview

def build_monthly_comparison(user_id, month_count=6):
    """Build a six-month income, expense, savings and category comparison."""

    today = date.today()
    current_month_start = date(today.year, today.month, 1)

    transactions = get_user_transactions(user_id)

    months = []

    # Create the requested sequence of calendar months.
    for offset in range(month_count - 1, -1, -1):
        month_date = add_months_to_date(
            current_month_start,
            -offset
        )

        month_key = month_date.strftime("%Y-%m")

        months.append({
            "key": month_key,
            "label": month_date.strftime("%b %Y"),
            "income": 0.0,
            "expenses": 0.0,
            "net": 0.0,
            "categories": {}
        })

    month_lookup = {
        item["key"]: item
        for item in months
    }

    # Add each transaction to its calendar month.
    for transaction in transactions:
        transaction_date = date.fromisoformat(
            transaction["transaction_date"]
        )

        month_key = transaction_date.strftime("%Y-%m")

        # Ignore transactions outside the comparison period.
        if month_key not in month_lookup:
            continue

        month = month_lookup[month_key]
        amount = float(transaction["amount"])

        if transaction["transaction_type"] == "income":
            month["income"] += amount

        elif transaction["transaction_type"] == "expense":
            month["expenses"] += amount

            category = transaction["category"]

            month["categories"][category] = (
                month["categories"].get(category, 0) + amount
            )

    # Calculate net savings for every month.
    for month in months:
        month["net"] = month["income"] - month["expenses"]

    current_month = months[-1]

    previous_month_date = add_months_to_date(
        current_month_start,
        -1
    )

    previous_month_key = previous_month_date.strftime("%Y-%m")

    previous_month = month_lookup.get(previous_month_key)

    if previous_month is None:
        previous_month = {
            "key": previous_month_key,
            "label": previous_month_date.strftime("%b %Y"),
            "income": 0.0,
            "expenses": 0.0,
            "net": 0.0,
            "categories": {}
        }

    def calculate_change(current_value, previous_value):
        difference = current_value - previous_value

        if previous_value == 0:
            percentage = None
            direction = "new" if current_value > 0 else "same"
        else:
            percentage = (
                difference / previous_value
            ) * 100

            if difference > 0:
                direction = "up"
            elif difference < 0:
                direction = "down"
            else:
                direction = "same"

        return {
            "difference": difference,
            "percentage": percentage,
            "direction": direction
        }

    changes = {
        "income": calculate_change(
            current_month["income"],
            previous_month["income"]
        ),
        "expenses": calculate_change(
            current_month["expenses"],
            previous_month["expenses"]
        ),
        "net": calculate_change(
            current_month["net"],
            previous_month["net"]
        )
    }

    # Compare spending by category for the two months.
    all_categories = set(
        current_month["categories"]
    ) | set(
        previous_month["categories"]
    )

    category_comparison = []

    for category in all_categories:
        current_amount = current_month["categories"].get(
            category, 0.0
        )

        previous_amount = previous_month["categories"].get(
            category, 0.0
        )

        category_comparison.append({
            "category": category,
            "current": current_amount,
            "previous": previous_amount,
            "change": calculate_change(
                current_amount,
                previous_amount
            )
        })

    category_comparison.sort(
        key=lambda item: item["current"],
        reverse=True
    )

    # Prepare relative bar widths for the six-month chart.
    max_monthly_value = max(
        [
            max(month["income"], month["expenses"])
            for month in months
        ] or [0]
    )

    for month in months:
        if max_monthly_value > 0:
            month["income_width"] = (
                month["income"] / max_monthly_value
            ) * 100

            month["expense_width"] = (
                month["expenses"] / max_monthly_value
            ) * 100
        else:
            month["income_width"] = 0

            month["expense_width"] = 0

    return {
        "months": months,
        "current": current_month,
        "previous": previous_month,
        "changes": changes,
        "categories": category_comparison,
        "previous_has_data": (
            previous_month["income"] > 0
            or previous_month["expenses"] > 0
        )
    }


def build_unusual_spending_overview(user_id):
    """
    Compare the most recently completed month with the average
    spending in the three completed months before it.
    """

    today = date.today()
    current_month_start = date(today.year, today.month, 1)

    # Analyse the last completed month, not the incomplete current month.
    analysed_month = add_months_to_date(
        current_month_start,
        -1
    )

    baseline_months = [
        add_months_to_date(analysed_month, -offset)
        for offset in (1, 2, 3)
    ]

    analysed_key = analysed_month.strftime("%Y-%m")

    baseline_keys = {
        month.strftime("%Y-%m")
        for month in baseline_months
    }

    analysed_totals = {}
    baseline_totals = {}
    baseline_has_expenses = False

    transactions = get_user_transactions(user_id)

    for transaction in transactions:
        if transaction["transaction_type"] != "expense":
            continue

        transaction_date = date.fromisoformat(
            transaction["transaction_date"]
        )

        month_key = transaction_date.strftime("%Y-%m")
        category = transaction["category"]
        amount = float(transaction["amount"])

        if month_key == analysed_key:
            analysed_totals[category] = (
                analysed_totals.get(category, 0.0) + amount
            )

        elif month_key in baseline_keys:
            baseline_has_expenses = True

            baseline_totals[category] = (
                baseline_totals.get(category, 0.0) + amount
            )

    alerts = []

    # Do not report new spending if there is no expense history
    # in the baseline period to compare against.
    if baseline_has_expenses:
        all_categories = (
            set(analysed_totals) | set(baseline_totals)
        )

        for category in all_categories:
            current_amount = analysed_totals.get(
                category,
                0.0
            )

            baseline_average = (
                baseline_totals.get(category, 0.0) / 3
            )

            difference = current_amount - baseline_average

            if current_amount <= 0:
                continue

            if baseline_average == 0:
                # A category with no spending in the baseline period.
                if current_amount >= 500:
                    alerts.append({
                        "category": category,
                        "current_amount": current_amount,
                        "baseline_average": 0.0,
                        "difference": current_amount,
                        "percentage": None,
                        "status": "new",
                        "explanation": (
                            f"You recorded ₹{current_amount:,.2f} "
                            f"in {category} during {analysed_month.strftime('%B %Y')}, "
                            "while there was no spending in this category "
                            "during the three comparison months."
                        )
                    })

                continue

            percentage = (
                difference / baseline_average
            ) * 100

            # Require both a meaningful rupee increase and percentage increase.
            if difference >= 500 and percentage >= 30:
                alerts.append({
                    "category": category,
                    "current_amount": current_amount,
                    "baseline_average": baseline_average,
                    "difference": difference,
                    "percentage": percentage,
                    "status": "increased",
                    "explanation": (
                        f"Your {category} spending increased by "
                        f"₹{difference:,.2f} ({percentage:.1f}%) "
                        f"compared with its average of "
                        f"₹{baseline_average:,.2f} across the "
                        "previous three months."
                    )
                })

    alerts.sort(
        key=lambda item: item["difference"],
        reverse=True
    )

    baseline_start = min(baseline_months)
    baseline_end = max(baseline_months)

    return {
        "analysed_month": analysed_month.strftime("%B %Y"),
        "baseline_label": (
            f"{baseline_start.strftime('%b %Y')} – "
            f"{baseline_end.strftime('%b %Y')}"
        ),
        "baseline_has_expenses": baseline_has_expenses,
        "alerts": alerts,
        "alert_count": len(alerts)
    }


def validate_password(password):
    if not password:
        return "Password is required."

    if len(password) < 12:
        return "Password must contain at least 12 characters."

    if len(password) > 128:
        return "Password cannot exceed 128 characters."

    return None

# SHARED TRANSACTION VALIDATION

def validate_transaction_form():
    transaction_type = request.form.get(
        "transaction_type", ""
    ).strip().lower()

    category = request.form.get(
        "category", ""
    ).strip()

    description = request.form.get(
        "description", ""
    ).strip()

    amount_text = request.form.get(
        "amount", ""
    ).strip()

    transaction_date = request.form.get(
        "transaction_date", ""
    ).strip()

    if transaction_type not in ("income", "expense"):
        return None, "Invalid transaction type."

    if category not in CATEGORIES:
        return None, "Invalid transaction category."

    if len(description) > 200:
        return None, "Description cannot exceed 200 characters."

    try:
        amount = float(amount_text)
    except (ValueError, TypeError):
        return None, "Enter a valid amount."

    if not math.isfinite(amount):
        return None, "Amount must be a finite number."

    if not 0 < amount <= 1_000_000_000:
        return None, "Amount must be greater than 0 and within the allowed limit."

    try:
        parsed_date = date.fromisoformat(transaction_date)
    except (ValueError, TypeError):
        return None, "Enter a valid transaction date."

    if parsed_date < date(1900, 1, 1):
        return None, "Transaction date cannot be before 1 January 1900."

    if parsed_date > date.today():
        return None, "Transaction date cannot be in the future."

    return {
        "transaction_type": transaction_type,
        "category": category,
        "description": description,
        "amount": amount,
        "transaction_date": transaction_date
    }, None

# Security headers

@app.after_request
def add_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"

    response.headers["Permissions-Policy"] = (
        "camera=(), microphone=(), geolocation=()"
    )

    response.headers["Content-Security-Policy-Report-Only"] = (
        "default-src 'self'; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "frame-ancestors 'none'; "
        "form-action 'self'"
    )

    if os.environ.get("APP_ENV") == "production":
        response.headers["Strict-Transport-Security"] = (
            "max-age=31536000; includeSubDomains"
        )

    return response

# HOME

@app.route("/")
def home():
    if "user_id" in session:
        return redirect(url_for("dashboard"))

    return redirect(url_for("login"))



# REGISTER

@app.route("/register", methods=["GET", "POST"])
@limiter.limit("10 per hour", methods=["POST"])
def register():

    if session.get("user_id"):
        return redirect(url_for("dashboard"))

    form_data = {
        "name": "",
        "email": ""
    }

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        form_data["name"] = name
        form_data["email"] = email

        if not name or not email or not password or not confirm_password:
            flash("Please fill in all fields.", "error")

        elif len(name) > 100:
            flash("Name must be 100 characters or fewer.", "error")

        elif len(email) > 254 or not re.fullmatch(
            r"[^@\s]+@[^@\s]+\.[^@\s]+", email
        ):
            flash("Please enter a valid email address.", "error")

        else:
            password_error = validate_password(password)

            if password_error:
                flash(password_error, "error")

            elif password != confirm_password:
                flash("Passwords do not match.", "error")

            else:
                success, message = register_user(name, email, password)

                if success:
                    user = get_user_by_email(email)

                    if user is None:
                        flash(
                            "Your account was created, but automatic sign-in "
                            "failed. Please log in.",
                            "warning"
                        )
                        return redirect(url_for("login"))

                    session.clear()
                    session.permanent = True
                    session["user_id"] = user["id"]
                    session["user_name"] = user["name"]
                    session["user_email"] = user["email"]

                    flash(
                        "Account created successfully! Welcome to SpendWise.",
                        "success"
                    )

                    return redirect(url_for("dashboard"))

                flash(message, "error")

    return render_template(
        "register.html",
        form_data=form_data
    )


# LOGIN

@app.route("/login", methods=["GET", "POST"])
@limiter.limit("5 per minute", methods=["POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        user = verify_user(email, password)

        if user:
            session.clear()
            session.permanent = True
            session["user_id"] = user["id"]
            session["user_name"] = user["name"]
            session["user_email"] = user["email"]

            flash("Welcome back!", "success")
            return redirect(url_for("dashboard"))

        flash("Invalid email or password.", "error")

    return render_template("login.html")


# DASHBOARD

@app.route("/dashboard")
def dashboard():
    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    user_id = session["user_id"]

    summary = get_transaction_summary(user_id)
    transactions = get_user_transactions(user_id)
    breakdown = get_expense_breakdown(user_id)

    # Get this month's budget information.
    month_start, next_month_start = get_current_month_range()

    budget_overview = get_user_budget_overview(
        user_id,
        month_start,
        next_month_start
    )

    safe_to_spend = build_safe_to_spend_overview(user_id)
    savings_goals = build_savings_goal_overview(user_id)

    loan_overview = build_loan_freedom_overview(user_id)
    monthly_comparison = build_monthly_comparison(user_id)
    recurring_overview = build_recurring_payment_overview(user_id)
    unusual_spending = build_unusual_spending_overview(user_id)

    chart_labels = [item["category"] for item in breakdown]
    chart_values = [item["total"] for item in breakdown]

    return render_template(
        "dashboard.html",
        name=session["user_name"],
        summary=summary,
        transactions=transactions,
        chart_labels=chart_labels,
        chart_values=chart_values,
        budget_overview=budget_overview,
        safe_to_spend=safe_to_spend,
        savings_goals=savings_goals,
        loan_overview=loan_overview,
        monthly_comparison=monthly_comparison,
        recurring_overview=recurring_overview,
        unusual_spending=unusual_spending
    )


# MONTHLY BUDGET GUARDIAN

@app.route("/budgets", methods=["GET", "POST"])
def budgets():

    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    user_id = session["user_id"]

    # Save or update a monthly budget.
    if request.method == "POST":

        category = request.form.get(
            "category", ""
        ).strip()

        amount_text = request.form.get(
            "monthly_limit", ""
        ).strip()

        # Validate category.
        if category not in BUDGET_CATEGORIES:
            flash("Choose a valid expense category.", "error")
            return redirect(url_for("budgets"))

        # Validate monthly budget amount.
        try:
            monthly_limit = float(amount_text)
        except (ValueError, TypeError):
            monthly_limit = 0

        if (
            not math.isfinite(monthly_limit)
            or not 0 < monthly_limit <= 1_000_000_000
        ):
            flash(
                "Enter a valid monthly budget greater than ₹0 "
                "and within the allowed limit.",
                "error"
            )
            return redirect(url_for("budgets"))

        # Save the budget.
        # If the user already has a budget for this category,
        # the database function updates its existing limit.
        save_user_budget(
            user_id,
            category,
            monthly_limit
        )

        flash(
            f"{category} monthly budget saved successfully!",
            "success"
        )

        return redirect(url_for("budgets"))

    # Display current month's budget overview.
    month_start, next_month_start = get_current_month_range()

    overview = get_user_budget_overview(
        user_id,
        month_start,
        next_month_start
    )

    return render_template(
        "budgets.html",
        budgets=overview,
        categories=BUDGET_CATEGORIES,
        current_month=date.today().strftime("%B %Y"),
        total_budget=sum(
            item["monthly_limit"] for item in overview
        ),
        total_spent=sum(
            item["spent"] for item in overview
        ),
        total_remaining=sum(
            item["remaining"] for item in overview
        )
    )


# DELETE MONTHLY BUDGET

@app.route(
    "/budgets/<int:budget_id>/delete",
    methods=["POST"]
)
def delete_budget_page(budget_id):

    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    # The database function checks both budget ID and user ID.
    # This prevents one user from deleting another user's budget.
    deleted = delete_user_budget(
        budget_id,
        session["user_id"]
    )

    if deleted:
        flash("Monthly budget deleted successfully.", "success")
    else:
        flash("Budget not found.", "error")

    return redirect(url_for("budgets"))


# ==========================================
# SAFE-TO-SPEND PLANNER
# ==========================================

@app.route("/safe-to-spend")
def safe_to_spend_page():
    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    overview = build_safe_to_spend_overview(
        session["user_id"]
    )

    return render_template(
        "safe_to_spend.html",
        overview=overview,
        today=date.today().isoformat()
    )


@app.route("/safe-to-spend/salary", methods=["POST"])
def save_salary_settings_page():
    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    user_id = session["user_id"]

    salary_text = request.form.get(
        "monthly_salary", ""
    ).strip()

    payday_text = request.form.get(
        "next_payday", ""
    ).strip()

    reserve_text = request.form.get(
        "savings_reserve", "0"
    ).strip()

    try:
        monthly_salary = float(salary_text)
        savings_reserve = float(reserve_text)
    except (ValueError, TypeError):
        flash("Enter valid salary and savings amounts.", "error")
        return redirect(url_for("safe_to_spend_page"))

    if (
        not math.isfinite(monthly_salary)
        or not 0 < monthly_salary <= 1_000_000_000
    ):
        flash("Enter a valid monthly salary greater than ₹0.", "error")
        return redirect(url_for("safe_to_spend_page"))

    if (
        not math.isfinite(savings_reserve)
        or not 0 <= savings_reserve <= 1_000_000_000
    ):
        flash("Enter a valid savings reserve.", "error")
        return redirect(url_for("safe_to_spend_page"))

    try:
        next_payday = date.fromisoformat(payday_text)
    except (ValueError, TypeError):
        flash("Enter a valid next payday.", "error")
        return redirect(url_for("safe_to_spend_page"))

    if next_payday < date.today():
        flash("Next payday cannot be in the past.", "error")
        return redirect(url_for("safe_to_spend_page"))

    save_salary_plan(
        user_id,
        monthly_salary,
        next_payday.isoformat(),
        savings_reserve
    )

    flash("Salary plan saved successfully!", "success")
    return redirect(url_for("safe_to_spend_page"))


@app.route("/safe-to-spend/obligations", methods=["POST"])
def add_obligation_page():
    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    name = request.form.get("name", "").strip()
    amount_text = request.form.get("amount", "").strip()
    obligation_type = request.form.get(
        "obligation_type", ""
    ).strip()
    due_date_text = request.form.get(
        "due_date", ""
    ).strip()

    if not name or len(name) > 100:
        flash("Enter a payment name of up to 100 characters.", "error")
        return redirect(url_for("safe_to_spend_page"))

    if obligation_type not in ("EMI", "Loan", "Fixed Bill"):
        flash("Choose a valid payment type.", "error")
        return redirect(url_for("safe_to_spend_page"))

    try:
        amount = float(amount_text)
    except (ValueError, TypeError):
        amount = 0

    if (
        not math.isfinite(amount)
        or not 0 < amount <= 1_000_000_000
    ):
        flash("Enter a valid payment amount greater than ₹0.", "error")
        return redirect(url_for("safe_to_spend_page"))

    try:
        due_date = date.fromisoformat(due_date_text)
    except (ValueError, TypeError):
        flash("Enter a valid payment due date.", "error")
        return redirect(url_for("safe_to_spend_page"))

    if due_date < date(1900, 1, 1):
        flash("Enter a valid payment due date.", "error")
        return redirect(url_for("safe_to_spend_page"))

    add_financial_obligation(
        session["user_id"],
        name,
        amount,
        obligation_type,
        due_date.isoformat()
    )

    flash("Payment obligation added successfully!", "success")
    return redirect(url_for("safe_to_spend_page"))


@app.route(
    "/safe-to-spend/obligations/<int:obligation_id>/paid",
    methods=["POST"]
)
def mark_obligation_paid_page(obligation_id):
    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    paid = mark_financial_obligation_paid(
        obligation_id,
        session["user_id"],
        date.today().isoformat()
    )

    if paid:
        flash(
            "Payment marked as paid and recorded as an expense.",
            "success"
        )
    else:
        flash("Payment not found or already paid.", "error")

    return redirect(url_for("safe_to_spend_page"))


@app.route(
    "/safe-to-spend/obligations/<int:obligation_id>/delete",
    methods=["POST"]
)
def delete_obligation_page(obligation_id):
    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    deleted = delete_financial_obligation(
        obligation_id,
        session["user_id"]
    )

    if deleted:
        flash("Payment obligation deleted.", "success")
    else:
        flash("Payment obligation not found.", "error")

    return redirect(url_for("safe_to_spend_page"))


# ==========================================
# RECURRING PAYMENTS & SMART REMINDERS
# ==========================================

@app.route("/recurring-payments")
def recurring_payments_page():

    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    overview = build_recurring_payment_overview(
        session["user_id"]
    )

    return render_template(
        "recurring_payments.html",
        overview=overview,
        today=date.today().isoformat()
    )


@app.route("/recurring-payments/add", methods=["POST"])
def add_recurring_payment_page():

    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    user_id = session["user_id"]

    name = request.form.get("name", "").strip()

    payment_type = request.form.get(
        "payment_type", ""
    ).strip()

    category = request.form.get(
        "category", ""
    ).strip()

    amount_text = request.form.get(
        "amount", ""
    ).strip()

    frequency = request.form.get(
        "frequency", ""
    ).strip()

    due_date_text = request.form.get(
        "next_due_date", ""
    ).strip()

    reminder_text = request.form.get(
        "reminder_days", "3"
    ).strip()

    if not name or len(name) > 100:
        flash("Enter a payment name of up to 100 characters.", "error")
        return redirect(url_for("recurring_payments_page"))

    valid_payment_types = (
        "Rent",
        "EMI",
        "Utility",
        "Subscription",
        "Insurance",
        "Other"
    )

    if payment_type not in valid_payment_types:
        flash("Choose a valid payment type.", "error")
        return redirect(url_for("recurring_payments_page"))

    if category not in BUDGET_CATEGORIES:
        flash("Choose a valid expense category.", "error")
        return redirect(url_for("recurring_payments_page"))

    try:
        amount = float(amount_text)
    except (ValueError, TypeError):
        amount = 0

    if (
        not math.isfinite(amount)
        or not 0 < amount <= 1_000_000_000
    ):
        flash("Enter a valid recurring payment amount.", "error")
        return redirect(url_for("recurring_payments_page"))

    valid_frequencies = (
        "weekly",
        "monthly",
        "quarterly",
        "yearly"
    )

    if frequency not in valid_frequencies:
        flash("Choose a valid payment frequency.", "error")
        return redirect(url_for("recurring_payments_page"))

    try:
        next_due_date = date.fromisoformat(due_date_text)
    except (ValueError, TypeError):
        flash("Enter a valid next due date.", "error")
        return redirect(url_for("recurring_payments_page"))

    if next_due_date < date(1900, 1, 1):
        flash("Enter a valid next due date.", "error")
        return redirect(url_for("recurring_payments_page"))

    try:
        reminder_days = int(reminder_text)
    except (ValueError, TypeError):
        reminder_days = -1

    if not 0 <= reminder_days <= 30:
        flash("Reminder days must be between 0 and 30.", "error")
        return redirect(url_for("recurring_payments_page"))

    create_recurring_payment(
        user_id,
        name,
        payment_type,
        category,
        amount,
        frequency,
        next_due_date.isoformat(),
        reminder_days
    )

    flash("Recurring payment added successfully!", "success")

    return redirect(url_for("recurring_payments_page"))


@app.route(
    "/recurring-payments/<int:payment_id>/paid",
    methods=["POST"]
)
def mark_recurring_payment_paid_page(payment_id):

    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    user_id = session["user_id"]

    expected_due_date_text = request.form.get(
        "expected_due_date", ""
    ).strip()

    try:
        expected_due_date = date.fromisoformat(
            expected_due_date_text
        )
    except (ValueError, TypeError):
        flash("Invalid recurring payment date.", "error")
        return redirect(url_for("recurring_payments_page"))

    payments = get_user_recurring_payments(user_id)

    payment = next(
        (
            item for item in payments
            if item["id"] == payment_id
        ),
        None
    )

    if (
        payment is None
        or not payment["is_active"]
        or payment["next_due_date"] != expected_due_date.isoformat()
    ):
        flash(
            "Payment not found or its schedule has already changed.",
            "error"
        )
        return redirect(url_for("recurring_payments_page"))

    next_due_date = calculate_next_recurring_due_date(
        expected_due_date,
        payment["frequency"]
    )

    paid = record_recurring_payment(
        payment_id,
        user_id,
        expected_due_date.isoformat(),
        date.today().isoformat(),
        next_due_date.isoformat()
    )

    if paid:
        flash(
            "Payment recorded as an expense. "
            "Your next due date has been updated.",
            "success"
        )
    else:
        flash(
            "This payment was already recorded or is no longer active.",
            "error"
        )

    return redirect(url_for("recurring_payments_page"))


@app.route(
    "/recurring-payments/<int:payment_id>/toggle",
    methods=["POST"]
)
def toggle_recurring_payment_page(payment_id):

    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    active_text = request.form.get(
        "is_active", ""
    ).strip()

    if active_text not in ("0", "1"):
        flash("Invalid recurring payment status.", "error")
        return redirect(url_for("recurring_payments_page"))

    updated = set_recurring_payment_active(
        payment_id,
        session["user_id"],
        active_text == "1"
    )

    if updated:
        flash(
            "Recurring payment status updated.",
            "success"
        )
    else:
        flash("Recurring payment not found.", "error")

    return redirect(url_for("recurring_payments_page"))


@app.route(
    "/recurring-payments/<int:payment_id>/delete",
    methods=["POST"]
)
def delete_recurring_payment_page(payment_id):

    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    deleted = delete_recurring_payment(
        payment_id,
        session["user_id"]
    )

    if deleted:
        flash(
            "Recurring payment plan deleted. "
            "Previously recorded expense transactions remain.",
            "success"
        )
    else:
        flash("Recurring payment not found.", "error")

    return redirect(url_for("recurring_payments_page"))


# ==========================================
# SAVINGS GOALS
# ==========================================

@app.route("/goals", methods=["GET", "POST"])
def savings_goals_page():

    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    user_id = session["user_id"]

    if request.method == "POST":

        name = request.form.get(
            "name", ""
        ).strip()

        target_text = request.form.get(
            "target_amount", ""
        ).strip()

        target_date_text = request.form.get(
            "target_date", ""
        ).strip()

        if not name or len(name) > 100:
            flash("Enter a goal name of up to 100 characters.", "error")
            return redirect(url_for("savings_goals_page"))

        try:
            target_amount = float(target_text)
        except (ValueError, TypeError):
            target_amount = 0

        if (
            not math.isfinite(target_amount)
            or not 0 < target_amount <= 1_000_000_000
        ):
            flash("Enter a valid target amount.", "error")
            return redirect(url_for("savings_goals_page"))

        try:
            target_date = date.fromisoformat(target_date_text)
        except (ValueError, TypeError):
            flash("Enter a valid target date.", "error")
            return redirect(url_for("savings_goals_page"))

        if target_date < date.today():
            flash("The target date cannot be in the past.", "error")
            return redirect(url_for("savings_goals_page"))

        create_savings_goal(
            user_id,
            name,
            target_amount,
            target_date.isoformat()
        )

        flash("Savings goal created successfully!", "success")
        return redirect(url_for("savings_goals_page"))

    goals = build_savings_goal_overview(user_id)
    loans = build_loan_freedom_overview(user_id)

    return render_template(
        "goals.html",
        goals=goals,
        loans=loans,
        today=date.today().isoformat(),
        total_goal_target=sum(g["target_amount"] for g in goals),
        total_goal_saved=sum(g["saved_amount"] for g in goals),
        total_goal_remaining=sum(g["remaining"] for g in goals)
    )


@app.route(
    "/goals/<int:goal_id>/contribute",
    methods=["POST"]
)
def contribute_to_goal_page(goal_id):

    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    amount_text = request.form.get(
        "amount", ""
    ).strip()

    note = request.form.get(
        "note", ""
    ).strip()

    try:
        amount = float(amount_text)
    except (ValueError, TypeError):
        amount = 0

    if (
        not math.isfinite(amount)
        or not 0 < amount <= 1_000_000_000
    ):
        flash("Enter a valid contribution amount.", "error")
        return redirect(url_for("savings_goals_page"))

    if len(note) > 150:
        flash("Contribution note is too long.", "error")
        return redirect(url_for("savings_goals_page"))

    saved = add_savings_contribution(
        goal_id,
        session["user_id"],
        amount,
        date.today().isoformat(),
        note
    )

    if saved:
        flash("Savings contribution recorded!", "success")
    else:
        flash(
            "Goal not found or contribution exceeds the remaining target.",
            "error"
        )

    return redirect(url_for("savings_goals_page"))


@app.route(
    "/goals/<int:goal_id>/delete",
    methods=["POST"]
)
def delete_savings_goal_page(goal_id):

    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    deleted = delete_savings_goal(
        goal_id,
        session["user_id"]
    )

    if deleted:
        flash("Savings goal deleted.", "success")
    else:
        flash("Savings goal not found.", "error")

    return redirect(url_for("savings_goals_page"))


# ==========================================
# EMI FREEDOM PLANNER
# ==========================================

@app.route("/loans", methods=["POST"])
def add_loan_plan_page():

    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    loan_name = request.form.get(
        "loan_name", ""
    ).strip()

    lender = request.form.get(
        "lender", ""
    ).strip()

    principal_text = request.form.get(
        "outstanding_principal", ""
    ).strip()

    rate_text = request.form.get(
        "annual_interest_rate", ""
    ).strip()

    emi_text = request.form.get(
        "monthly_emi", ""
    ).strip()

    extra_text = request.form.get(
        "extra_monthly_payment", "0"
    ).strip()

    due_date_text = request.form.get(
        "next_due_date", ""
    ).strip()

    if (
        not loan_name
        or len(loan_name) > 100
        or len(lender) > 100
    ):
        flash("Enter valid loan and lender names.", "error")
        return redirect(url_for("savings_goals_page"))

    try:
        principal = float(principal_text)
        annual_rate = float(rate_text)
        monthly_emi = float(emi_text)
        extra_payment = float(extra_text)
    except (ValueError, TypeError):
        flash("Enter valid loan amounts and interest rate.", "error")
        return redirect(url_for("savings_goals_page"))

    if (
        not math.isfinite(principal)
        or not 0 < principal <= 1_000_000_000
    ):
        flash("Enter a valid outstanding loan balance.", "error")
        return redirect(url_for("savings_goals_page"))

    if (
        not math.isfinite(annual_rate)
        or not 0 <= annual_rate <= 100
    ):
        flash("Interest rate must be between 0% and 100%.", "error")
        return redirect(url_for("savings_goals_page"))

    if (
        not math.isfinite(monthly_emi)
        or not 0 < monthly_emi <= 1_000_000_000
    ):
        flash("Enter a valid monthly EMI.", "error")
        return redirect(url_for("savings_goals_page"))

    if (
        not math.isfinite(extra_payment)
        or not 0 <= extra_payment <= 1_000_000_000
    ):
        flash("Enter a valid extra monthly payment.", "error")
        return redirect(url_for("savings_goals_page"))

    try:
        next_due_date = date.fromisoformat(due_date_text)
    except (ValueError, TypeError):
        flash("Enter a valid next payment date.", "error")
        return redirect(url_for("savings_goals_page"))

    regular_projection = simulate_loan_payoff(
        principal,
        annual_rate,
        monthly_emi
    )

    accelerated_projection = simulate_loan_payoff(
        principal,
        annual_rate,
        monthly_emi + extra_payment
    )

    if not accelerated_projection:
        flash(
            "Your EMI plus extra payment is not enough to repay "
            "this loan under the entered interest rate. "
            "Check the figures.",
            "error"
        )
        return redirect(url_for("savings_goals_page"))

    create_loan_plan(
        session["user_id"],
        loan_name,
        lender,
        principal,
        annual_rate,
        monthly_emi,
        extra_payment,
        next_due_date.isoformat()
    )

    flash("Loan added to EMI Freedom Planner!", "success")
    return redirect(url_for("savings_goals_page"))


@app.route(
    "/loans/<int:loan_id>/delete",
    methods=["POST"]
)
def delete_loan_plan_page(loan_id):

    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    deleted = delete_loan_plan(
        loan_id,
        session["user_id"]
    )

    if deleted:
        flash("Loan plan deleted.", "success")
    else:
        flash("Loan plan not found.", "error")

    return redirect(url_for("savings_goals_page"))


# MONTH-TO-MONTH FINANCIAL COMPARISON

@app.route("/monthly-comparison")
def monthly_comparison_page():

    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    comparison = build_monthly_comparison(
        session["user_id"]
    )

    return render_template(
        "monthly_comparison.html",
        comparison=comparison
    )


# UNUSUAL SPENDING DETECTOR

@app.route("/unusual-spending")
def unusual_spending_page():

    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    overview = build_unusual_spending_overview(
        session["user_id"]
    )

    return render_template(
        "unusual_spending.html",
        overview=overview
    )


# ALL TRANSACTIONS

@app.route("/transactions")
def all_transactions():
    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    # Read filters from the URL.
    search = request.args.get("search", "").strip()
    transaction_type = request.args.get("type", "").lower()
    category = request.args.get("category", "")
    start_date = request.args.get("start_date", "")
    end_date = request.args.get("end_date", "")

    # Ignore invalid filter selections.
    if transaction_type not in ["", "income", "expense"]:
        transaction_type = ""

    if category not in [""] + CATEGORIES:
        category = ""

    # Validate date filters.
    try:
        if start_date:
            date.fromisoformat(start_date)
    except ValueError:
        start_date = ""

    try:
        if end_date:
            date.fromisoformat(end_date)
    except ValueError:
        end_date = ""

    if start_date and end_date and start_date > end_date:
        flash("Start date cannot be later than end date.", "warning")
        start_date = ""
        end_date = ""

    # Fetch only this user's transactions.
    transactions = get_user_transactions(session["user_id"])

    # Apply the selected filters.
    filtered_transactions = []

    for transaction in transactions:
        if transaction_type:
            if transaction["transaction_type"] != transaction_type:
                continue

        if category and transaction["category"] != category:
            continue

        if start_date and transaction["transaction_date"] < start_date:
            continue

        if end_date and transaction["transaction_date"] > end_date:
            continue

        if search:
            searchable_text = " ".join([
                str(transaction["category"] or ""),
                str(transaction["description"] or ""),
                str(transaction["amount"]),
                str(transaction["transaction_date"]),
                str(transaction["transaction_type"])
            ]).lower()

            if search.lower() not in searchable_text:
                continue

        filtered_transactions.append(transaction)

    return render_template(
        "all_transactions.html",
        transactions=filtered_transactions,
        categories=CATEGORIES,
        filters={
            "search": search,
            "type": transaction_type,
            "category": category,
            "start_date": start_date,
            "end_date": end_date
        },
        result_count=len(filtered_transactions)
    )


# ADD TRANSACTION

@app.route("/add-transaction", methods=["GET", "POST"])
def add_transaction_page():
    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    form_data = {
        "transaction_type": "",
        "category": "",
        "description": "",
        "amount": "",
        "transaction_date": date.today().isoformat()
    }

    if request.method == "POST":

        # Preserve submitted values if validation fails.
        form_data = {
            "transaction_type": request.form.get("transaction_type", ""),
            "category": request.form.get("category", ""),
            "description": request.form.get("description", ""),
            "amount": request.form.get("amount", ""),
            "transaction_date": request.form.get("transaction_date", "")
        }

        transaction, error = validate_transaction_form()

        if error:
            flash(error, "error")

            return render_template(
                "add_transaction.html",
                categories=CATEGORIES,
                today=date.today().isoformat(),
                form_data=form_data
            )

        add_transaction(
            session["user_id"],
            transaction["amount"],
            transaction["transaction_type"],
            transaction["category"],
            transaction["description"],
            transaction["transaction_date"]
        )

        flash("Transaction added successfully!", "success")
        return redirect(url_for("dashboard"))

    return render_template(
        "add_transaction.html",
        categories=CATEGORIES,
        today=date.today().isoformat(),
        form_data=form_data
    )


# EDIT TRANSACTION

@app.route("/edit-transaction/<int:transaction_id>", methods=["GET", "POST"])
def edit_transaction_page(transaction_id):
    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    user_id = session["user_id"]
    transaction = get_transaction_by_id(transaction_id, user_id)

    if transaction is None:
        flash("Transaction not found.", "error")
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        updated_data, error = validate_transaction_form()

        if error:
            flash(error, "error")
        else:
            updated = update_transaction(
                transaction_id,
                user_id,
                updated_data["amount"],
                updated_data["transaction_type"],
                updated_data["category"],
                updated_data["description"],
                updated_data["transaction_date"]
            )

            if updated:
                flash("Transaction updated successfully!", "success")
            else:
                flash("Unable to update this transaction.", "error")

            return redirect(url_for("all_transactions"))

    return render_template(
        "edit_transaction.html",
        transaction=transaction,
        categories=CATEGORIES
    )


# DELETE TRANSACTION

@app.route("/delete-transaction/<int:transaction_id>", methods=["POST"])
def delete_transaction_page(transaction_id):
    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    deleted = delete_transaction(
        transaction_id,
        session["user_id"]
    )

    if deleted:
        flash("Transaction deleted successfully.", "success")
    else:
        flash("Transaction not found.", "error")

    return redirect(url_for("all_transactions"))


# ANALYTICS

@app.route("/analytics")
def analytics():
    if "user_id" not in session:
        flash("Please log in first.", "error")
        return redirect(url_for("login"))

    user_id = session["user_id"]

    breakdown = get_expense_breakdown(user_id)
    summary = get_transaction_summary(user_id)

    chart_labels = [item["category"] for item in breakdown]
    chart_values = [item["total"] for item in breakdown]

    return render_template(
        "analytics.html",
        breakdown=breakdown,
        summary=summary,
        chart_labels=chart_labels,
        chart_values=chart_values
    )


# FINANCE CALCULATOR

@app.route("/calculator")
def calculator():
    if "user_id" not in session:
        flash("Please log in to access the finance calculator.", "warning")
        return redirect(url_for("login"))

    return render_template("calculator.html")


# LOGOUT

@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have been logged out successfully.", "success")
    return redirect(url_for("login"))


# RUN APPLICATION

if __name__ == "__main__":

    with app.app_context():

        # Initialize database if not already initialized earlier.
        initialize_database()

        # Create automatic startup backup.
        backup_path = backup_database()

        print("\nSpendWise automatic backup created:")
        print(backup_path)

    # Disable the reloader to prevent duplicate startup backups.
    app.run(
    debug=os.environ.get("APP_ENV") != "production",
    use_reloader=False
)