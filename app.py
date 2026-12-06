import os
import re
import math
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
    delete_financial_obligation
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