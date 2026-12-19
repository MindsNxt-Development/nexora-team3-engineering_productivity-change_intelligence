"""Invoice PDF rendering."""

def render_invoice(invoice):
    return f"Invoice {invoice['id']} total {invoice['total']}"
