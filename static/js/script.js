// Password Hide/Show feature
function togglePassword(inputId, button) {
    const passwordInput = document.getElementById(inputId);

    if (!passwordInput) return;

    if (passwordInput.type === "password") {
        passwordInput.type = "text";
        button.textContent = "Hide";
    } else {
        passwordInput.type = "password";
        button.textContent = "Show";
    }
}

// Format amounts in Indian Rupees.
function formatCurrency(amount) {
    return new Intl.NumberFormat("en-IN", {
        style: "currency",
        currency: "INR",
        maximumFractionDigits: 2
    }).format(amount);
}

// Read and validate a positive numeric input.
function getPositiveNumber(id, label, allowZero = false) {
    const field = document.getElementById(id);
    const value = Number(field.value);

    if (
        field.value.trim() === "" ||
        !Number.isFinite(value) ||
        (allowZero ? value < 0 : value <= 0)
    ) {
        throw new Error(
            allowZero
                ? `${label} cannot be negative.`
                : `Please enter a valid ${label}.`
        );
    }

    return value;
}

// Display a result or validation message.
function showCalculatorResult(id, content, isError = false) {
    const result = document.getElementById(id);

    if (!result) return;

    result.textContent = content;
    result.classList.add("show");
    result.classList.toggle("error", isError);
}

// Simple Interest: SI = (P × R × T) / 100
function calculateSimpleInterest() {
    try {
        const principal = getPositiveNumber(
            "si-principal", "principal amount"
        );
        const rate = getPositiveNumber("si-rate", "interest rate", true);
        const time = getPositiveNumber("si-time", "time");

        const interest = (principal * rate * time) / 100;
        const total = principal + interest;

        showCalculatorResult(
            "si-result",
            `Interest: ${formatCurrency(interest)} | Total Amount: ${formatCurrency(total)}`
        );
    } catch (error) {
        showCalculatorResult("si-result", error.message, true);
    }
}

// Compound Interest: A = P(1 + R/n)^(n×t)
function calculateCompoundInterest() {
    try {
        const principal = getPositiveNumber(
            "ci-principal", "principal amount"
        );
        const rate = getPositiveNumber("ci-rate", "interest rate", true);
        const time = getPositiveNumber("ci-time", "time");
        const frequency = Number(
            document.getElementById("ci-frequency").value
        );

        if (!Number.isFinite(frequency) || frequency <= 0) {
            throw new Error("Please select a valid compounding frequency.");
        }

        const amount = principal * Math.pow(
            1 + rate / (100 * frequency),
            frequency * time
        );

        if (!Number.isFinite(amount)) {
            throw new Error("The entered values are too large to calculate.");
        }

        const interest = amount - principal;

        showCalculatorResult(
            "ci-result",
            `Interest Earned: ${formatCurrency(interest)} | Final Amount: ${formatCurrency(amount)}`
        );
    } catch (error) {
        showCalculatorResult("ci-result", error.message, true);
    }
}

// EMI calculation.
function calculateEMI() {
    try {
        const principal = getPositiveNumber(
            "emi-principal", "loan amount"
        );
        const annualRate = getPositiveNumber(
            "emi-rate", "interest rate", true
        );
        const years = getPositiveNumber("emi-years", "loan duration");

        const months = years * 12;

        if (!Number.isFinite(months) || months <= 0) {
            throw new Error("Please enter a valid loan duration.");
        }

        const monthlyRate = annualRate / (12 * 100);

        let emi;

        if (monthlyRate === 0) {
            emi = principal / months;
        } else {
            const factor = Math.pow(1 + monthlyRate, months);
            emi = principal * monthlyRate * factor / (factor - 1);
        }

        if (!Number.isFinite(emi)) {
            throw new Error("The entered values are too large to calculate.");
        }

        const totalPayment = emi * months;
        const totalInterest = totalPayment - principal;

        showCalculatorResult(
            "emi-result",
            `Monthly EMI: ${formatCurrency(emi)} | Total Interest: ${formatCurrency(totalInterest)} | Total Payment: ${formatCurrency(totalPayment)}`
        );
    } catch (error) {
        showCalculatorResult("emi-result", error.message, true);
    }
}

// Savings Goal: monthly savings = remaining goal / months.
function calculateSavingsGoal() {
    try {
        const target = getPositiveNumber(
            "savings-target", "target amount"
        );
        const current = getPositiveNumber(
            "savings-current", "current savings", true
        );
        const months = getPositiveNumber(
            "savings-months", "number of months"
        );

        if (!Number.isInteger(months)) {
            throw new Error("Please enter a whole number of months.");
        }

        const remaining = Math.max(target - current, 0);
        const monthlySavings = remaining / months;

        if (remaining === 0) {
            showCalculatorResult(
                "savings-result",
                "Congratulations! You have already reached your savings goal."
            );
            return;
        }

        showCalculatorResult(
            "savings-result",
            `Remaining Amount: ${formatCurrency(remaining)} | Save Each Month: ${formatCurrency(monthlySavings)}`
        );
    } catch (error) {
        showCalculatorResult("savings-result", error.message, true);
    }
}

// Dismiss application notifications.
document.addEventListener("click", function (event) {
    const closeButton = event.target.closest(".flash-close");

    if (!closeButton) return;

    const message = closeButton.closest(".flash-message");

    if (message) {
        message.remove();
    }
});

// Allow Enter to run the relevant calculator.
document.addEventListener("keydown", function (event) {
    if (event.key !== "Enter") return;

    const field = event.target;
    if (!field || !field.id) return;

    const calculatorActions = {
        "si-principal": calculateSimpleInterest,
        "si-rate": calculateSimpleInterest,
        "si-time": calculateSimpleInterest,
        "ci-principal": calculateCompoundInterest,
        "ci-rate": calculateCompoundInterest,
        "ci-time": calculateCompoundInterest,
        "ci-frequency": calculateCompoundInterest,
        "emi-principal": calculateEMI,
        "emi-rate": calculateEMI,
        "emi-years": calculateEMI,
        "savings-target": calculateSavingsGoal,
        "savings-current": calculateSavingsGoal,
        "savings-months": calculateSavingsGoal
    };

    const action = calculatorActions[field.id];

    if (action) {
        event.preventDefault();
        action();
    }
});

// Allow Enter to submit ordinary forms.
// Enter in textareas still creates a new line.
document.addEventListener("keydown", function (event) {
    if (event.key !== "Enter" || event.shiftKey) return;

    const field = event.target;

    if (
        !field ||
        field.tagName === "TEXTAREA" ||
        field.tagName === "BUTTON"
    ) return;

    if (field.closest(".calculator-fields")) return;

    const form = field.closest("form");

    if (
        !form ||
        field.type === "submit" ||
        field.type === "button" ||
        field.tagName === "SELECT"
    ) return;

    event.preventDefault();

    if (typeof form.requestSubmit === "function") {
        form.requestSubmit();
    } else {
        form.submit();
    }
});
