import os
import re
from datetime import date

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
    register_user,
    verify_user,
    add_transaction,
    get_user_transactions,
    get_transaction_by_id,
    update_transaction,
    delete_transaction,
    get_transaction_summary,
    get_expense_breakdown
)


app = Flask(__name__, instance_relative_config=True)

app.config["SECRET_KEY"] = os.environ.get(
    "SECRET_KEY",
    "dev-only-change-this-secret-key"
)

app.config["DATABASE"] = os.path.join(
    app.instance_path,
    "spendwise.db"
)

app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

csrf = CSRFProtect(app)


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


# SHARED TRANSACTION VALIDATION

def validate_transaction_form():
    transaction_type = request.form.get(
        "transaction_type", ""
    ).lower()

    category = request.form.get("category", "")
    description = request.form.get("description", "").strip()
    amount_text = request.form.get("amount", "").strip()
    transaction_date = request.form.get("transaction_date", "")

    try:
        amount = float(amount_text)
    except (ValueError, TypeError):
        amount = 0

    if transaction_type not in ["income", "expense"]:
        return None, "Please select a valid transaction type."

    if category not in CATEGORIES:
        return None, "Please select a valid category."

    if not 0 < amount <= 1000000000:
        return None, "Please enter a valid positive amount."

    try:
        date.fromisoformat(transaction_date)
    except (ValueError, TypeError):
        return None, "Please select a valid transaction date."

    if len(description) > 200:
        return None, "Description must be 200 characters or fewer."

    return {
        "amount": amount,
        "transaction_type": transaction_type,
        "category": category,
        "description": description,
        "transaction_date": transaction_date
    }, None


# HOME

@app.route("/")
def home():
    if "user_id" in session:
        return redirect(url_for("dashboard"))

    return redirect(url_for("login"))


# REGISTER

@app.route("/register", methods=["GET", "POST"])
def register():
    if "user_id" in session:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if not name or not email or not password or not confirm_password:
            flash("Please fill in all fields.", "error")

        elif len(name) > 100:
            flash("Name must be 100 characters or fewer.", "error")

        elif len(email) > 254 or not re.fullmatch(
            r"[^@\s]+@[^@\s]+\.[^@\s]+", email
        ):
            flash("Please enter a valid email address.", "error")

        elif len(password) < 8:
            flash("Password must contain at least 8 characters.", "error")

        elif password != confirm_password:
            flash("Passwords do not match.", "error")

        else:
            success, message = register_user(name, email, password)

            if success:
                flash(message, "success")
                return redirect(url_for("login"))

            flash(message, "error")

    return render_template("register.html")


# LOGIN

@app.route("/login", methods=["GET", "POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        user = verify_user(email, password)

        if user:
            session.clear()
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

    chart_labels = [item["category"] for item in breakdown]
    chart_values = [item["total"] for item in breakdown]

    return render_template(
        "dashboard.html",
        name=session["user_name"],
        summary=summary,
        transactions=transactions,
        chart_labels=chart_labels,
        chart_values=chart_values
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

    if request.method == "POST":
        transaction, error = validate_transaction_form()

        if error:
            flash(error, "error")
        else:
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
        today=date.today().isoformat()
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
    app.run(debug=True)
