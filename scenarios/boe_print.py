"""The simulator's own training Bill of Entry, as a PDF.

This is our design, not the customs form: the declaration's sections in the
order of the simulator's tabs, every page marked as a training sample.
"""

from io import BytesIO
from xml.sax.saxutils import escape

from django.utils.timezone import localtime
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import BaseDocTemplate, Frame, KeepTogether, PageTemplate, Paragraph, Spacer, Table, TableStyle

from .boe_bills import CHA_NAME

INK = colors.HexColor("#1E1B3A")
BRAND = colors.HexColor("#4338CA")
PALE = colors.HexColor("#EEF0FF")
LINE = colors.HexColor("#C9CCE3")
MUTED = colors.HexColor("#5B5F7A")
NOTICE = "TRAINING SAMPLE - FICTITIOUS - NOT FOR COMMERCIAL USE"
MARGIN = 14 * mm
WIDTH = A4[0] - 2 * MARGIN


def _style(name, **options):
    return ParagraphStyle(name, **{"fontName": "Helvetica", "fontSize": 8, "leading": 10, "textColor": INK, **options})


LABEL = _style("label", fontSize=6.5, leading=8, textColor=MUTED)
VALUE = _style("value", fontName="Helvetica-Bold")
CELL = _style("cell", leading=9)
CELL_RIGHT = _style("cell-right", leading=9, alignment=2)
TOTAL_RIGHT = _style("total-right", fontName="Helvetica-Bold", alignment=2)
HEAD = _style("head", fontName="Helvetica-Bold", fontSize=7, textColor=BRAND)
HEAD_RIGHT = _style("head-right", fontName="Helvetica-Bold", fontSize=7, textColor=BRAND, alignment=2)
SECTION = _style("section", fontName="Helvetica-Bold", fontSize=10, leading=13, textColor=BRAND)


def _paragraph(value, style):
    text = escape(str(value if value is not None else "").strip()).replace("\r\n", "\n").replace("\n", "<br/>")
    return Paragraph(text or "&nbsp;", style)


def _section(title):
    return [Spacer(1, 2.2 * mm), _paragraph(title, SECTION), Spacer(1, 0.8 * mm)]


def _fields(rows, columns=4):
    """Labels over values; the last field of a short row takes the space left."""
    style = [
        ("BOX", (0, 0), (-1, -1), 0.6, LINE), ("LINEBELOW", (0, 0), (-1, -2), 0.4, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    data = []
    for index, row in enumerate(rows):
        data.append([[_paragraph(label, LABEL), _paragraph(value, VALUE)] for label, value in row] + [""] * (columns - len(row)))
        if len(row) < columns:
            style.append(("SPAN", (len(row) - 1, index), (columns - 1, index)))
    return Table(data, colWidths=[WIDTH / columns] * columns, style=TableStyle(style))


def _grid(headings, rows, widths, right=(), total=None):
    data = [[_paragraph(text, HEAD_RIGHT if i in right else HEAD) for i, text in enumerate(headings)]]
    data += [[_paragraph(text, CELL_RIGHT if i in right else CELL) for i, text in enumerate(row)] for row in rows]
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), PALE), ("LINEBELOW", (0, 0), (-1, -1), 0.35, LINE), ("BOX", (0, 0), (-1, -1), 0.6, LINE),
        ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.6), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]
    if total:
        data.append([_paragraph(text, TOTAL_RIGHT if i in right else VALUE) for i, text in enumerate(total)])
        style.append(("BACKGROUND", (0, -1), (-1, -1), PALE))
    return Table(data, colWidths=[WIDTH * share for share in widths], repeatRows=1, style=TableStyle(style))


def _page(declaration, state, title="Training Bill of Entry"):
    is_draft = not declaration.declaration_no
    number = f"Job No. {declaration.job_no}" if is_draft else f"Training BOE No. {declaration.declaration_no}"
    return _page_frame(number, declaration.job_no, state, title, is_draft)


def _page_frame(number, footer, state, title, is_draft=False):
    """Every page: the title band, the training notice, the footer and the watermark."""

    def draw(pdf, doc):
        width, height = A4
        pdf.saveState()
        pdf.setFillColor(BRAND)
        pdf.rect(0, height - 22 * mm, width, 22 * mm, stroke=0, fill=1)
        pdf.setFillColor(colors.white)
        pdf.setFont("Helvetica-Bold", 8)
        pdf.drawString(MARGIN, height - 8 * mm, "CUSTOMS TRAINING SIMULATOR")
        pdf.setFont("Helvetica-Bold", 15)
        pdf.drawString(MARGIN, height - 15.5 * mm, title)
        pdf.setFont("Helvetica-Bold", 10)
        pdf.drawRightString(width - MARGIN, height - 8.5 * mm, "DRAFT COPY" if is_draft else state.upper()[:48])
        pdf.setFont("Helvetica", 8.5)
        pdf.drawRightString(width - MARGIN, height - 15.5 * mm, number)
        pdf.setFillColor(PALE)
        pdf.rect(0, height - 27 * mm, width, 5 * mm, stroke=0, fill=1)
        pdf.setFillColor(BRAND)
        pdf.setFont("Helvetica-Bold", 7)
        pdf.drawCentredString(width / 2, height - 25.4 * mm, NOTICE)
        pdf.setFillColor(MUTED)
        pdf.setFont("Helvetica", 7)
        pdf.drawString(MARGIN, 8 * mm, "Every party, shipment, value and number shown is fictitious.")
        pdf.drawRightString(width - MARGIN, 8 * mm, f"{footer}   |   Page {doc.page}")
        pdf.setFillColor(colors.Color(0.26, 0.22, 0.79, alpha=0.06))
        pdf.translate(width / 2, height / 2)
        pdf.rotate(45)
        pdf.setFont("Helvetica-Bold", 60)
        pdf.drawCentredString(0, 10, "TRAINING")
        pdf.drawCentredString(0, -50, "DRAFT COPY" if is_draft else "SAMPLE")
        pdf.restoreState()

    return draw


def build_training_boe_pdf(context, tax, state):
    """``context`` is the declaration page's own; ``tax`` the Tax tab's figures."""
    declaration = context["declaration"]
    general, bl = context["general_values"], context["bl_values"]
    shown, header = context["summary_display"], context["summary_header"]
    currency = shown["currency_code"] or "FCY"

    def party(code, name):
        return ", ".join(part for part in (code, name) if part)

    story = _section("Declaration") + [_fields([
        [("Job No.", declaration.job_no), ("BOE No.", declaration.declaration_no or "Issued on Submit"),
         ("Status", state), ("Submission Date", header["submission_date"])],
        [("Regime", general["regime"].replace(" \u2014 ", ", ")), ("Customs Office", shown["customs_office"]),
         ("CL. Plan", "DPM, Declaration Post-Arrival"), ("UCR No.", general["ucr_no"])],
    ])]
    story += _section("Parties") + [_fields([
        [("Importer", party(context["importer_code"], context["importer_name"])), ("Importer Address", general["importer_address"])],
        [("Exporter", general["exporter_name"]), ("Exporter Address", general["exporter_address"])],
        [("Consignee", party(context["consignee_code"], context["consignee_name"])), ("Consignee Address", general["consignee_address"])],
        [("Declarant", party(general["declarant_code"], general["declarant_name"])), ("Declarant Address", general["declarant_address"])],
    ], columns=2)]
    containers = "\n".join(", ".join(str(row.get(key)) for key in ("number", "size") if row.get(key)) for row in shown["containers"])
    story += _section("Transport") + [_fields([
        [("Transport Mode", declaration.ucr.transport_mode), ("Vessel Name", bl["vessel_name"]),
         ("Voyage/Flight No.", bl["voyage_no"]), ("Nationality", shown["nationality"])],
        [("Manifest No.", bl["manifest_no"]), ("BL/AWB No.", bl["bl_awb_no"]),
         ("Place of Shipment", bl["place_of_landing"]), ("Port of Unloading", bl["port_of_loading"])],
        [("Gross Weight(Kgs)", shown["gross_weight"]), ("Net Weight(Kgs)", shown["net_weight"]),
         (f"Total Package ({shown['package_unit']})", shown["package_count"]), ("Location of Goods", shown["location"])],
        [("Container / Chassis", containers), ("Marks and Numbers", bl["marks_numbers"])],
    ])]
    amounts = ("fob", "freight", "insurance", "other", "invoice")
    story += _section("Invoice") + [
        _fields([[("Delivery Terms", shown["delivery_term"]), ("Delivery Place", context["invoice_values"]["delivery_place"]),
                  ("Currency", shown["currency"]), ("Exchange Rate", context["invoice_values"]["exchange_rate"])]]),
        Spacer(1, 1.5 * mm),
        _grid(["", "FOB", "Freight", "Insurance", "Other Costs", "Total Invoice"],
              [[f"FCY ({currency})"] + [shown[f"{key}_fcy"] for key in amounts],
               ["NCY (GHS)"] + [shown[f"{key}_ncy"] for key in amounts]],
              [.15, .17, .17, .17, .17, .17], right=(1, 2, 3, 4, 5)),
    ]
    story += _section("Tax Summary") + [_grid(
        ["Tax Code", "Tax", "Amount Exempted(GHS)", "Amount Payable(GHS)"],
        [[row["code"], row["name"], row["exempted"], row["payable"]] for row in tax["declaration_rows"]],
        [.1, .46, .22, .22], right=(2, 3), total=["", "Total Taxes", tax["totals"]["exempted"], tax["totals"]["payable"]])]

    taxes = {item["index"]: item for item in tax["items"]}
    for detail, row in zip(context["item_details"], context["item_rows"]):
        item_tax = taxes.get(detail["index"], {"rows": [], "payable": "0.00"})
        item_currency = detail["currency_code"] or currency
        story.append(KeepTogether(_section(f"Item {detail['item_no']}") + [
            _fields([
                [("Description", detail["description"])],
                [("HS Code", detail["hs_code"]), ("CPC", detail["cpc"]), ("Zone", detail["zone"]), ("Country of Origin", detail["country_of_origin"])],
                [("Package Quantity", f"{detail['package_quantity']} {detail['package_unit']}"), ("Item Quantity", f"{detail['item_quantity']} {detail['item_quantity_unit']}"),
                 ("Gross Weight(Kgs)", row["gross_weight"]), ("Net Weight(Kgs)", row["net_weight"])],
                [(f"FOB FCY ({item_currency})", row["fob_fcy"]), (f"Freight FCY ({item_currency})", row["freight_fcy"]),
                 (f"Insurance FCY ({item_currency})", row["insurance_fcy"]), ("Customs Value NCY (GHS)", row["customs_value_ncy"])],
            ]),
            Spacer(1, 1.5 * mm),
            _grid(["Tax Code", "Tax", "Tax Base", "Rate(%)", "Amount Payable(GHS)"],
                  [[entry["code"], entry["name"], entry["base"], entry["rate"], entry["payable"]] for entry in item_tax["rows"]],
                  [.1, .4, .18, .12, .2], right=(2, 3, 4), total=["", "Total Taxes by Item", "", "", item_tax["payable"]]),
        ]))

    documents = [[doc["code"], doc["name"], doc["reference"]] for doc in context["system_documents"] + context["user_documents"]]
    story.append(KeepTogether(_section("Documents") + [
        _grid(["Document Code", "Description", "Document Reference No."], documents, [.15, .45, .4])]))

    return _build(story, declaration, state)


def _build(story, declaration, state, title="Training Bill of Entry", page=None):
    output = BytesIO()
    doc = BaseDocTemplate(output, pagesize=A4, title=title, author="Customs Training Simulator")
    frame = Frame(MARGIN, 13 * mm, WIDTH, A4[1] - 43 * mm, 0, 0, 0, 0)
    doc.addPageTemplates(PageTemplate(frames=frame, onPage=page or _page(declaration, state, title)))
    doc.build(story)
    return output.getvalue()


def build_opt_in_out_pdf(request, receipt=False):
    """The Product Group Fee bill of an Opt In/Out request, or its payment receipt once paid."""
    bill = request.bills.first()
    payment = bill.payments.first() if bill and bill.received_at else None
    title = "Training Payment Receipt" if receipt else "Training Product Group Fee Bill"
    state = "Paid" if bill and bill.received_at else "Issued"
    rows = [
        [("Bill No.", bill.number if bill else ""), ("Bill Type", "Product Group Fee"), ("Issue Date", f"{localtime(bill.issued_at):%d/%m/%Y}" if bill else ""),
         ("Due Date", f"{bill.due_date:%d/%m/%Y}" if bill else "")],
        [("Opt No.", request.opt_no), ("MDA", "GSA, Ghana Standards Authority" if request.mda == "GSA" else request.mda),
         ("MDA Branch", f"{request.branch_code}, {request.branch_name}"), ("Status", state)],
        [("Importer", f"{request.importer_code}, {request.importer_name}"), ("Importer Address", request.importer_address)],
    ]
    if receipt and bill and bill.received_at:
        rows.append([("Receipt Date", f"{localtime(bill.received_at):%d/%m/%Y}"), ("Payment Reference", payment.reference if payment else ""),
                     ("Amount Paid(GHS)", f"{bill.amount:,.2f}"), ("Expiry Date", f"{request.expiry_date:%d/%m/%Y}" if request.expiry_date else "")])
    story = _section("Payment Receipt" if receipt else "Bill") + [_fields(rows)]
    items = [[item.code, item.name, f"{item.fee:,.2f}", "GHS", f"{item.fee:,.2f}"] for item in request.items.all()]
    story += _section("Product Groups") + [_grid(
        ["Product Group Code", "Product Group Name", "Product Group Fee", "Currency", "Product Group Fee(GHS)"], items,
        [.16, .44, .15, .1, .15], right=(2, 4), total=["", "Total Product Group Fee", f"{bill.amount:,.2f}" if bill else "", "GHS", ""])]
    story += [Spacer(1, 1.5 * mm), _paragraph("The total is the highest product group fee, once.", CELL),
              _paragraph("FOR PERSONAL EFFECTS SEE THE DIRECTOR GENERAL OR HIS REPRESENTATIVE", CELL)]
    return _build(story, None, state, title, page=_page_frame(f"Training Opt No. {request.opt_no}", request.opt_no, state, title))


def build_bill_pdf(context, bill):
    """The simulator's own tax bill: the General bill lists its taxes, the CHA Levy its association."""
    declaration, figures = context["declaration"], context["assessment"]["figures"]
    importer = ", ".join(part for part in (context["importer_code"], context["importer_name"]) if part)
    amount = f"{bill.amount:,.2f}"
    payment = bill.payments.first() if bill.received_at else None
    paid = [[("Receipt Date", f"{localtime(bill.received_at):%d/%m/%Y}"), ("Payment Reference", payment.reference if payment else "")]] if bill.received_at else []
    story = _section("Bill") + [_fields([
        [("Bill No.", bill.number), ("Bill Type", bill.get_kind_display()), ("Issue Date", f"{localtime(bill.issued_at):%d/%m/%Y}"), ("Due Date", f"{bill.due_date:%d/%m/%Y}")],
        [("BOE No.", declaration.declaration_no), ("UCR No.", declaration.ucr.ucr_no), ("Customs Office", context["summary_display"]["customs_office"]),
         ("Status", bill.status)],
        [("Importer", importer), ("Importer Address", context["general_values"]["importer_address"])],
        *paid,
    ])]
    if bill.kind == bill.Kind.GENERAL:
        rows = [[row["code"], row["name"], row["payable"]] for row in figures["declaration_rows"]]
        story += _section("Taxes") + [_grid(["Tax Code", "Tax", "Amount Payable(GHS)"], rows, [.12, .63, .25], right=(2,), total=["", "Total", amount])]
    else:
        story += _section("Levy") + [_grid(["Association", "Amount Payable(GHS)"], [[CHA_NAME, amount]], [.75, .25], right=(1,), total=["Total", amount])]
    return _build(story, declaration, "Paid" if bill.received_at else bill.status, "Training Tax Bill")


def build_assessment_notice_pdf(context):
    """The simulator's own Assessment Notice: assessed values, taxes and bills of an accepted BOE."""
    declaration, assessment = context["declaration"], context["assessment"]
    values, figures = assessment["values"], assessment["figures"]
    importer = ", ".join(part for part in (context["importer_code"], context["importer_name"]) if part)
    amounts = ("fob", "freight", "insurance", "other_costs", "customs_value")
    story = _section("Declaration") + [_fields([
        [("BOE No.", declaration.declaration_no), ("Job No.", declaration.job_no), ("Regime", context["general_values"]["regime"].replace(" \u2014 ", ", ")),
         ("Customs Office", context["summary_display"]["customs_office"])],
        [("UCR No.", declaration.ucr.ucr_no), ("Submission Date", context["summary_header"]["submission_date"]), ("Importer", importer)],
    ])]
    story += _section("Assessed Value") + [_grid(
        ["", "Total FOB", "Total Freight", "Total Insurance", "Total Other Costs", "Total CIF"],
        [[assessment["currency"] or "FCY"] + [values[f"{key}_fcy"] for key in amounts], ["GHS"] + [values[f"{key}_ncy"] for key in amounts]],
        [.15, .17, .17, .17, .17, .17], right=(1, 2, 3, 4, 5))]
    story += _section("Assessed Taxes") + [_grid(
        ["Tax Code", "Tax", "Amount Exempted(GHS)", "Amount Payable(GHS)"],
        [[row["code"], row["name"], row["exempted"], row["payable"]] for row in figures["declaration_rows"]],
        [.1, .46, .22, .22], right=(2, 3), total=["", "Total Taxes", figures["totals"]["exempted"], figures["totals"]["payable"]])]
    story.append(KeepTogether(_section("Bill Information") + [
        _grid(["Bill No.", "Payable Amount(GHS)", "Bill Type", "Issue Date", "Due Date", "Status"],
              [[bill["number"], bill["amount"], bill["type"], f"{localtime(bill['issued_at']):%d/%m/%Y}", f"{bill['due_date']:%d/%m/%Y}", bill["status"]]
               for bill in assessment["bills"]],
              [.28, .18, .12, .13, .13, .16], right=(1,)),
        Spacer(1, 1.5 * mm),
        _paragraph(f"The CHA Levy is paid to {CHA_NAME}.", CELL),
    ]))
    return _build(story, declaration, "Accepted", "Training Assessment Notice")
