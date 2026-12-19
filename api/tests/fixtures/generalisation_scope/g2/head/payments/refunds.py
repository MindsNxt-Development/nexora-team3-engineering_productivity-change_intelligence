"""Refunds for completed payments."""

def refund(payment, now):
    return {"status": "refunded", "payment_id": payment["id"], "refunded_at": now}
