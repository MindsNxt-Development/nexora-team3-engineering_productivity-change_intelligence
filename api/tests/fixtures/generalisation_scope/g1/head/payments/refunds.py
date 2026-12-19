"""Refunds for completed payments."""

def refund(payment, now):
    age_days = (now - payment["paid_at"]).days
    if age_days > 30:
        raise ValueError("refunds are allowed only within 30 days of payment")
    return {"status": "refunded", "payment_id": payment["id"], "refunded_at": now}
