"""Aggregated data for the Sirius Dispatch dashboard (imogi_finance/page/sirius_dispatch)."""

from urllib.parse import urlparse

import frappe
from frappe.utils import add_days, add_months, flt, get_first_day, get_last_day, getdate, nowdate, date_diff, cint
from frappe.utils.pdf import get_pdf

MONTHS_ID_LONG = [
	"Januari", "Februari", "Maret", "April", "Mei", "Juni",
	"Juli", "Agustus", "September", "Oktober", "November", "Desember",
]

APPROVAL_DOCTYPES = [
	{"doctype": "Expense Request", "amount_field": "amount", "pending_states": ["Pending Review"]},
	{"doctype": "Additional Budget Request", "amount_field": "amount", "pending_states": ["Pending Approval"]},
	{"doctype": "Budget Reclass Request", "amount_field": "amount", "pending_states": ["Pending Approval"]},
	{
		"doctype": "Internal Charge Request",
		"amount_field": "total_amount",
		"pending_states": ["Pending L1 Approval", "Pending L2 Approval", "Pending L3 Approval"],
	},
	{
		"doctype": "Administrative Payment Voucher",
		"amount_field": "amount",
		"pending_states": ["Pending Approval"],
	},
]

MONTHS_ID = [
	"Jan", "Feb", "Mar", "Apr", "Mei", "Jun",
	"Jul", "Agu", "Sep", "Okt", "Nov", "Des",
]


@frappe.whitelist()
def get_filter_meta():
	"""Year range for the period filter, derived from the earliest Delivery Order Towing on record."""
	frappe.only_for(["System Manager", "Sales Manager", "Accounts Manager"])

	current_year = getdate(nowdate()).year
	min_date = frappe.db.sql(
		"select min(tanggal_do) from `tabDelivery Order Towing` where docstatus = 1"
	)[0][0]
	start_year = getdate(min_date).year if min_date else current_year
	return {"years": list(range(current_year, start_year - 1, -1))}


@frappe.whitelist()
def get_dashboard_data(period_type="all", period_date=None, period_year=None, period_month=None, period_week=None):
	"""period_type: "day" | "week" | "month" | "year" | "all".
	- "day" uses period_date (YYYY-MM-DD).
	- "week"/"month" use period_year + period_month (1-12); "week" also needs period_week (1-5,
	  counting Nth 7-day block of the month: 1-7, 8-14, 15-21, 22-28, 29-end).
	- "year" uses period_year.
	- "all" ignores every other arg and aggregates since the beginning of operations."""
	frappe.only_for(["System Manager", "Sales Manager", "Accounts Manager"])

	today = getdate(nowdate())
	period = _resolve_period(period_type, period_date, cint(period_year), cint(period_month), cint(period_week), today)

	piutang = _get_piutang(period["start"], period["end"])
	hutang = _get_hutang_supplier(period["start"], period["end"])
	uang_jalan = _get_uang_jalan_per_rute(period["start"], period["end"])
	approval = _get_approval_pending(period["start"], period["end"])
	kpi = _get_kpi(period["start"], period["end"], period["prev_start"], period["prev_end"], piutang, uang_jalan, approval)
	pnl = _get_pnl(period["start"], period["end"], kpi)
	trend = _get_trend(period_type, period["end"])
	pipeline = _get_pipeline(period["start"], period["end"], approval)

	return {
		"period_label": period["label"],
		"comparison_label": period["comparison_label"],
		"is_partial_period": period["is_partial"],
		"kpi": kpi,
		"pnl": pnl,
		"trend": trend,
		"piutang_list": piutang["list"],
		"piutang_aging": piutang["aging"],
		"piutang_total": piutang["total"],
		"hutang_per_supplier": hutang["rows"],
		"hutang_total": hutang["total"],
		"hutang_supplier_count": hutang["supplier_count"],
		"hutang_count": hutang["count"],
		"pipeline": pipeline,
		"uang_jalan_per_rute": uang_jalan["rows"],
		"uang_jalan_total": uang_jalan["total"],
		"uang_jalan_route_count": uang_jalan["route_count"],
	}


def _resolve_period(period_type, period_date, period_year, period_month, period_week, today):
	if not period_type or period_type == "all":
		return {
			"start": None, "end": today, "label": "Semua Waktu",
			"comparison_label": None, "is_partial": False,
			"prev_start": None, "prev_end": None,
		}

	year = period_year or today.year
	month = period_month or today.month

	if period_type == "day":
		ref = getdate(period_date) if period_date else today
		start = end = ref
		full_end = ref
		label = f"{ref.day} {MONTHS_ID_LONG[ref.month - 1]} {ref.year}"
		comparison_label = "vs kemarin"
		prev_start = prev_end = add_days(ref, -1)

	elif period_type == "week":
		week = period_week or 1
		month_first = getdate(f"{year}-{month:02d}-01")
		last_day = get_last_day(month_first)
		start_day = (week - 1) * 7 + 1
		end_day = min(start_day + 6, last_day.day)
		start = getdate(f"{year}-{month:02d}-{start_day:02d}")
		full_end = getdate(f"{year}-{month:02d}-{end_day:02d}")
		end = min(full_end, today)
		label = f"Minggu {week} · {MONTHS_ID_LONG[month - 1]} {year} ({start_day}-{end_day})"
		comparison_label = "vs minggu lalu"
		prev_start = add_days(start, -7)
		prev_end = add_days(full_end, -7)

	elif period_type == "year":
		start = getdate(f"{year}-01-01")
		full_end = getdate(f"{year}-12-31")
		end = min(full_end, today)
		label = str(year)
		comparison_label = "vs tahun lalu"
		prev_start = getdate(f"{year - 1}-01-01")
		prev_end = getdate(f"{year - 1}-12-31")

	else:  # month
		month_first = getdate(f"{year}-{month:02d}-01")
		start = get_first_day(month_first)
		full_end = get_last_day(month_first)
		end = min(full_end, today)
		label = f"{MONTHS_ID_LONG[month - 1]} {year}"
		comparison_label = "vs bulan lalu"
		prev_ref = add_months(month_first, -1)
		prev_start = get_first_day(prev_ref)
		prev_end = get_last_day(prev_ref)

	return {
		"start": start, "end": end, "label": label,
		"comparison_label": comparison_label, "is_partial": end < full_end,
		"prev_start": prev_start, "prev_end": prev_end,
	}


# HPP = GL Expense entries against Cost of Goods Sold accounts, same as the "COGS" grouping the
# standard Profit and Loss Statement report shows (e.g. "51 - COGS Bisnis"). Shared between
# _omzet_hpp_for_period (to include it in HPP) and _get_pnl (to exclude it from Beban
# Operasional) so the two can never drift out of sync with each other.
_HPP_ACCOUNT_CONDITION = "coalesce(acc.account_type, '') = 'Cost of Goods Sold'"


def _gl_root_type_amount(period_start, period_end, root_type, extra_where=""):
	"""Sum of GL Entry (credit-debit for Income, debit-credit for Expense) for the default
	company's accounts of the given root_type. Mirrors how the standard Profit and Loss
	Statement report totals each side, so dashboard figures reconcile with it."""
	company = frappe.db.get_single_value("Global Defaults", "default_company")
	if not company:
		return 0

	# Secondary finance books (e.g. a parallel depreciation book) post their own GL Entry rows
	# for the same transactions. The P&L report only counts the company's default book (or blank/
	# null finance_book) - without this filter, any non-default book gets summed a second time.
	default_finance_book = frappe.get_cached_value("Company", company, "default_finance_book") or ""

	date_condition = "and gl.posting_date between %(start)s and %(end)s" if period_start else "and gl.posting_date <= %(end)s"
	sign = "gl.credit - gl.debit" if root_type == "Income" else "gl.debit - gl.credit"
	rows = frappe.db.sql(
		f"""
		select sum({sign}) amt
		from `tabGL Entry` gl
		inner join `tabAccount` acc on acc.name = gl.account
		where gl.is_cancelled = 0
			and gl.company = %(company)s
			and acc.root_type = %(root_type)s
			and (gl.finance_book is null or gl.finance_book in ('', %(default_finance_book)s))
			{extra_where}
			{date_condition}
		""",
		{
			"company": company, "root_type": root_type, "start": period_start, "end": period_end,
			"default_finance_book": default_finance_book,
		},
		as_dict=1,
	)
	return flt(rows[0].amt) if rows and rows[0].amt else 0


def _omzet_hpp_for_period(start, end):
	"""Omzet and HPP sourced from GL Entry (submitted, posted transactions only) instead of the
	Delivery Order Towing's own fields, so they reconcile 1:1 with the Profit and Loss Statement
	report. This means a DO only counts once its Sales Invoice/uang-jalan PI is actually
	submitted - not as soon as the operational record is filled in."""
	omzet = _gl_root_type_amount(start, end, "Income")
	hpp = _gl_root_type_amount(start, end, "Expense", extra_where=f"and {_HPP_ACCOUNT_CONDITION}")
	return omzet, hpp


def _period_date_filter(period_start, period_end, fieldname="tanggal_do"):
	"""Empty dict for "all time" (period_start is None); a between-filter otherwise."""
	if not period_start:
		return {}
	return {fieldname: ["between", [period_start, period_end]]}


def _get_kpi(period_start, period_end, prev_start, prev_end, piutang, uang_jalan, approval):
	omzet, hpp = _omzet_hpp_for_period(period_start, period_end)
	laba_kotor = omzet - hpp
	margin_kotor_pct = (laba_kotor / omzet * 100) if omzet else None

	omzet_change_pct = None
	if prev_start:
		prev_omzet, _ = _omzet_hpp_for_period(prev_start, prev_end)
		omzet_change_pct = ((omzet - prev_omzet) / prev_omzet * 100) if prev_omzet else None

	date_filter = _period_date_filter(period_start, period_end)

	do_aktif_rows = frappe.get_all(
		"Delivery Order Towing",
		filters={"docstatus": 1, "status": ["not in", ["Done", "Cancelled"]], **date_filter},
		fields=["status"],
	)
	dalam_perjalanan = sum(1 for r in do_aktif_rows if r.status == "Pick Up")
	tunggu_dokumen = sum(1 for r in do_aktif_rows if r.status in ("Delivered", "Awaiting Dokument"))

	return {
		"omzet": omzet,
		"omzet_change_pct": omzet_change_pct,
		"laba_kotor": laba_kotor,
		"margin_kotor_pct": margin_kotor_pct,
		"piutang_belum_ditagih": piutang["total"],
		"piutang_count": piutang["count"],
		"uang_jalan_belum_cair": uang_jalan["total"],
		"uang_jalan_count": uang_jalan["count"],
		"do_aktif": len(do_aktif_rows),
		"do_aktif_jalan": dalam_perjalanan,
		"do_aktif_tunggu_dokumen": tunggu_dokumen,
		"approval_pending_amount": approval["amount"],
		"approval_pending_count": approval["count"],
	}


def _get_approval_pending(period_start=None, period_end=None):
	total_amount = 0
	total_count = 0
	breakdown = []
	for cfg in APPROVAL_DOCTYPES:
		if not frappe.db.exists("DocType", cfg["doctype"]):
			continue
		filters = {"docstatus": 1, "workflow_state": ["in", cfg["pending_states"]]}
		if period_start:
			filters["creation"] = ["between", [period_start, f"{period_end} 23:59:59"]]
		rows = frappe.get_all(cfg["doctype"], filters=filters, fields=[cfg["amount_field"]])
		count = len(rows)
		amount = sum(flt(r.get(cfg["amount_field"])) for r in rows)
		total_count += count
		total_amount += amount
		breakdown.append({"doctype": cfg["doctype"], "count": count, "amount": amount})
	return {"amount": total_amount, "count": total_count, "breakdown": breakdown}


def _get_pnl(period_start, period_end, kpi):
	# Beban Operasional is every non-COGS Expense GL entry - COGS is already counted in
	# kpi["laba_kotor"] via _omzet_hpp_for_period.
	beban_operasional = _gl_root_type_amount(
		period_start, period_end, "Expense", extra_where=f"and not ({_HPP_ACCOUNT_CONDITION})"
	)

	laba_bersih = kpi["laba_kotor"] - beban_operasional
	margin_bersih_pct = (laba_bersih / kpi["omzet"] * 100) if kpi["omzet"] else None

	return {
		"omzet": kpi["omzet"],
		"hpp": kpi["omzet"] - kpi["laba_kotor"],
		"laba_kotor": kpi["laba_kotor"],
		"beban_operasional": beban_operasional,
		"laba_bersih": laba_bersih,
		"margin_bersih_pct": margin_bersih_pct,
	}


def _get_trend(period_type, end_date):
	"""Trend granularity follows the selected filter: days for "day", weeks for "week",
	years for "year", and months (the original behaviour) for "month"/"all"."""
	if period_type == "day":
		return _trend_days(end_date, 14)
	if period_type == "week":
		return _trend_weeks(end_date, 8)
	if period_type == "year":
		return _trend_years(end_date, 5)
	return _trend_months(end_date, 6)


def _trend_days(end_date, n):
	labels, omzet_series, laba_series = [], [], []
	for i in range(n - 1, -1, -1):
		d = add_days(end_date, -i)
		omzet, hpp = _omzet_hpp_for_period(d, d)
		labels.append(f"{d.day} {MONTHS_ID[d.month - 1]}")
		omzet_series.append(omzet)
		laba_series.append(omzet - hpp)
	return {"months": labels, "omzet": omzet_series, "laba_kotor": laba_series}


def _trend_weeks(end_date, n):
	monday = add_days(end_date, -end_date.weekday())
	labels, omzet_series, laba_series = [], [], []
	for i in range(n - 1, -1, -1):
		start = add_days(monday, -7 * i)
		end = min(add_days(start, 6), end_date)
		omzet, hpp = _omzet_hpp_for_period(start, end)
		labels.append(f"{start.day}/{start.month}")
		omzet_series.append(omzet)
		laba_series.append(omzet - hpp)
	return {"months": labels, "omzet": omzet_series, "laba_kotor": laba_series}


def _trend_months(end_date, n):
	labels, omzet_series, laba_series = [], [], []
	for i in range(n - 1, -1, -1):
		ref = add_months(end_date, -i)
		start = get_first_day(ref)
		end = min(get_last_day(ref), end_date)
		omzet, hpp = _omzet_hpp_for_period(start, end)
		labels.append(f"{MONTHS_ID[ref.month - 1]} {str(ref.year)[2:]}")
		omzet_series.append(omzet)
		laba_series.append(omzet - hpp)
	return {"months": labels, "omzet": omzet_series, "laba_kotor": laba_series}


def _trend_years(end_date, n):
	labels, omzet_series, laba_series = [], [], []
	for i in range(n - 1, -1, -1):
		y = end_date.year - i
		start = getdate(f"{y}-01-01")
		end = min(getdate(f"{y}-12-31"), end_date)
		omzet, hpp = _omzet_hpp_for_period(start, end)
		labels.append(str(y))
		omzet_series.append(omzet)
		laba_series.append(omzet - hpp)
	return {"months": labels, "omzet": omzet_series, "laba_kotor": laba_series}


def _get_piutang(period_start=None, period_end=None):
	"""Real Accounts Receivable: submitted Sales Invoices still carrying an outstanding balance
	(invoiced, not yet paid) - not "DO done but not invoiced yet" (that's a separate, earlier
	stage of the pipeline, already visible via the Pipeline/DO Aktif cards)."""
	rows = frappe.get_all(
		"Sales Invoice",
		filters={
			"docstatus": 1,
			"outstanding_amount": [">", 0],
			**_period_date_filter(period_start, period_end, fieldname="posting_date"),
		},
		fields=["name", "customer_name", "outstanding_amount", "posting_date"],
	)

	today = getdate(nowdate())
	aging = {"0-30": 0, "30-60": 0, "60-90": 0, ">90": 0}
	enriched = []
	for r in rows:
		posting_date = getdate(r.posting_date)
		umur = date_diff(today, posting_date)
		amount = flt(r.outstanding_amount)

		if umur <= 30:
			aging["0-30"] += amount
		elif umur <= 60:
			aging["30-60"] += amount
		elif umur <= 90:
			aging["60-90"] += amount
		else:
			aging[">90"] += amount

		enriched.append({
			"do": r.name,
			"customer": r.customer_name or "-",
			"selesai": str(posting_date),
			"umur": umur,
			"nilai": amount,
		})

	enriched.sort(key=lambda x: x["nilai"], reverse=True)
	total = sum(e["nilai"] for e in enriched)
	return {"list": enriched[:10], "aging": aging, "total": total, "count": len(enriched)}


def _get_hutang_supplier(period_start=None, period_end=None):
	"""Real Accounts Payable: submitted Purchase Invoices still carrying an outstanding
	balance, grouped per supplier. The mirror image of _get_piutang - money already
	committed to suppliers (uang jalan, operasional, sparepart) but not paid out yet.

	Keyed off outstanding_amount, never the `status` field: events/payment_entry.py
	rewrites Purchase Invoice.status back to "Unpaid" for bank payments awaiting
	reconciliation, so a status-based filter would double-count invoices that are in
	fact already settled."""
	rows = frappe.get_all(
		"Purchase Invoice",
		filters={
			"docstatus": 1,
			"outstanding_amount": [">", 0],
			**_period_date_filter(period_start, period_end, fieldname="posting_date"),
		},
		fields=["name", "supplier", "supplier_name", "outstanding_amount", "due_date"],
	)

	today = getdate(nowdate())
	by_supplier = {}
	for r in rows:
		# Keyed by supplier id so a dashboard row can drill into a filtered list view;
		# supplier_name is only what gets displayed.
		key = r.supplier or r.supplier_name or ""
		bucket = by_supplier.setdefault(key, {
			"supplier": key,
			"supplier_name": r.supplier_name or r.supplier or "Supplier belum diisi",
			"count": 0,
			"amount": 0,
			"overdue": 0,
		})
		bucket["count"] += 1
		bucket["amount"] += flt(r.outstanding_amount)
		if r.due_date and getdate(r.due_date) < today:
			bucket["overdue"] += 1

	rows_sorted = sorted(by_supplier.values(), key=lambda x: x["amount"], reverse=True)
	total = sum(r["amount"] for r in rows_sorted)
	return {
		"rows": rows_sorted[:5],
		"total": total,
		"supplier_count": len(rows_sorted),
		"count": len(rows),
	}


def _get_pipeline(period_start, period_end, approval):
	rows = frappe.get_all(
		"Delivery Order Towing",
		filters={"docstatus": 1, "status": ["!=", "Cancelled"], **_period_date_filter(period_start, period_end)},
		fields=["status"],
	)
	antrian = sum(1 for r in rows if r.status in ("Draft", "Assigned"))
	dalam_perjalanan = sum(1 for r in rows if r.status == "Pick Up")
	tunggu_dokumen = sum(1 for r in rows if r.status in ("Delivered", "Awaiting Dokument"))
	selesai = sum(1 for r in rows if r.status == "Done")
	return {
		"antrian": antrian,
		"dalam_perjalanan": dalam_perjalanan,
		"delivered_tunggu_dokumen": tunggu_dokumen,
		"selesai_invoiced": selesai,
		"masih_diproses": antrian + dalam_perjalanan + tunggu_dokumen,
		"approval_breakdown": approval["breakdown"],
	}


def _get_uang_jalan_per_rute(period_start=None, period_end=None):
	"""Uang jalan still owed to drivers: the Purchase Order DO-submit creates for uang jalan
	(custom_delivery_order set), where custom_payment_status hasn't reached "Paid" yet."""
	po_rows = frappe.get_all(
		"Purchase Order",
		filters={
			"docstatus": 1,
			"custom_delivery_order": ["is", "set"],
			"custom_payment_status": ["!=", "Paid"],
			**_period_date_filter(period_start, period_end, fieldname="transaction_date"),
		},
		fields=["name", "custom_delivery_order", "grand_total"],
	)

	do_routes = {}
	do_names = [r.custom_delivery_order for r in po_rows if r.custom_delivery_order]
	if do_names:
		do_rows = frappe.get_all(
			"Delivery Order Towing",
			filters={"name": ["in", do_names]},
			fields=["name", "kota_pickup", "kota_tujuan", "lokasi_pickup", "lokasi_tujuan"],
		)
		do_routes = {d.name: d for d in do_rows}

	by_route = {}
	for r in po_rows:
		do = do_routes.get(r.custom_delivery_order)
		origin = (do.kota_pickup or do.lokasi_pickup if do else None) or "Asal belum diisi"
		dest = (do.kota_tujuan or do.lokasi_tujuan if do else None) or "Tujuan belum diisi"
		key = f"{origin} → {dest}"
		if key not in by_route:
			by_route[key] = {"rute": key, "count": 0, "amount": 0}
		by_route[key]["count"] += 1
		by_route[key]["amount"] += flt(r.grand_total)

	rows_sorted = sorted(by_route.values(), key=lambda x: x["amount"], reverse=True)
	total = sum(r["amount"] for r in rows_sorted)
	return {"rows": rows_sorted[:5], "total": total, "route_count": len(rows_sorted), "count": len(po_rows)}


@frappe.whitelist()
def dashboard_pdf(html, filename="dashboard-manager.pdf", orientation="Landscape"):
	"""Render a client-captured snapshot of the Dashboard Manager page to PDF for download."""
	frappe.only_for(["System Manager", "Sales Manager", "Accounts Manager"])

	pdf_content = get_pdf(
		html,
		{
			"orientation": orientation,
			"proxy": "http://0.0.0.0:0",
			"bypass-proxy-for": urlparse(frappe.utils.get_url(allow_header_override=False)).hostname,
			"load-error-handling": "ignore",
			# Without this wkhtmltopdf renders at a narrow default viewport, which trips our own
			# max-width:900px "mobile" CSS and collapses every card to a single stacked column.
			"viewport-size": "1600x1000",
			"margin-top": "8mm",
			"margin-bottom": "8mm",
			"margin-left": "8mm",
			"margin-right": "8mm",
		},
	)
	frappe.local.response.filename = filename
	frappe.local.response.filecontent = pdf_content
	frappe.local.response.type = "pdf"
