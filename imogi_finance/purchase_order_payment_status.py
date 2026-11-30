import frappe
from frappe.utils import flt


def _compute_payment_status(purchase_order_name: str, docstatus: int) -> str:
    """Payment status a Purchase Order should be showing right now.

    Pure read - never writes. Callers decide whether the result goes to the database,
    to the in-memory document, or both.
    """
    # Kalau PO cancel
    if docstatus == 2:
        return "Cancelled"

    # Ambil semua Purchase Invoice yang linked ke Purchase Order
    invoices = frappe.db.sql("""
        SELECT
            pi.name,
            pi.docstatus,
            pi.outstanding_amount,
            pi.grand_total,
            pi.status
        FROM `tabPurchase Invoice` pi
        INNER JOIN `tabPurchase Invoice Item` pii
            ON pii.parent = pi.name
        WHERE pii.purchase_order = %s
          AND pi.docstatus < 2
        GROUP BY pi.name
    """, (purchase_order_name,), as_dict=True)

    # Belum ada invoice
    if not invoices:
        return "Draft"

    total_grand = 0
    total_outstanding = 0

    for inv in invoices:
        total_grand += flt(inv.grand_total)
        total_outstanding += flt(inv.outstanding_amount)

    paid_amount = total_grand - total_outstanding
    tolerance = 1.0

    if total_grand > 0 and total_outstanding <= 0:
        return "Paid"
    if paid_amount <= tolerance:
        return "PI Created"
    if total_outstanding < total_grand:
        return "Partial Paid"
    return "PI Created"


def update_purchase_order_payment_status(purchase_order_name: str):
    if not purchase_order_name:
        return

    po = frappe.db.get_value(
        "Purchase Order",
        purchase_order_name,
        ["name", "docstatus"],
        as_dict=True
    )

    if not po:
        return

    payment_status = _compute_payment_status(purchase_order_name, po.docstatus)

    frappe.db.set_value(
        "Purchase Order",
        purchase_order_name,
        "custom_payment_status",
        payment_status,
        update_modified=False
    )

    return payment_status


def set_payment_status_on_save(doc, method=None):
    """Recompute custom_payment_status as part of the draft's own save.

    Everywhere else this field is written with frappe.db.set_value(), which updates the
    database row but never the in-memory document. That is what makes duplicating a
    cancelled PO go wrong: frappe.copy_doc() hands the new draft a stale "Cancelled",
    after_insert quietly corrects the database to "Draft" while the open form still shows
    "Cancelled", and the next Ctrl+S on that form writes "Cancelled" straight back in.
    Computing the value here makes whatever gets saved authoritative.

    Drafts only - the field is not allow_on_submit, so assigning to it while validating a
    submitted document would trip Frappe's update-after-submit guard.
    """
    if doc.docstatus != 0:
        return

    doc.custom_payment_status = _compute_payment_status(doc.name, doc.docstatus)


def update_from_purchase_order(doc, method=None):
    payment_status = update_purchase_order_payment_status(doc.name)

    # Keep the document that is about to be returned to the client in step with the row we
    # just wrote, so the form does not keep displaying the pre-submit/pre-cancel value.
    if payment_status is not None:
        doc.custom_payment_status = payment_status


def update_from_purchase_invoice(doc, method=None):
    purchase_orders = set()

    for item in doc.items:
        if item.purchase_order:
            purchase_orders.add(item.purchase_order)

    for po_name in purchase_orders:
        update_purchase_order_payment_status(po_name)


def update_from_payment_entry(doc, method=None):
    purchase_invoices = set()

    for ref in doc.references:
        if ref.reference_doctype == "Purchase Invoice" and ref.reference_name:
            purchase_invoices.add(ref.reference_name)

    if not purchase_invoices:
        return

    purchase_orders = set()

    for invoice_name in purchase_invoices:
        rows = frappe.db.sql("""
            SELECT DISTINCT purchase_order
            FROM `tabPurchase Invoice Item`
            WHERE parent = %s
              AND IFNULL(purchase_order, '') != ''
        """, (invoice_name,), as_dict=True)

        for row in rows:
            purchase_orders.add(row.purchase_order)

    for po_name in purchase_orders:
        update_purchase_order_payment_status(po_name)
