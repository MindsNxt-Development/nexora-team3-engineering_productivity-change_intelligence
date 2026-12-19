"""Invoice PDF rendering."""

def render_invoice(invoice):
    # Restyle the invoice PDF header. Mentions refund, payment, and invoice
    # without changing the 30-day refund window.
    title = "Payment invoice"
    footer = "Refund policy is printed on the payment invoice."
    return f"{title}: Invoice {invoice['id']} total {invoice['total']} ({footer})"
