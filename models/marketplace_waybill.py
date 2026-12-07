import base64
import logging
import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class MarketplaceWaybill(models.Model):
    _name = "marketplace.waybill"
    _description = "Marketplace Shipping Waybill"
    _order = "create_date desc, id desc"
    _rec_name = "waybill_number"

    waybill_number = fields.Char(
        string="Waybill / Resi Number",
        required=True,
        index=True,
        copy=False,
    )
    marketplace_channel = fields.Selection(
        selection=[
            ("tiktok", "TikTok Shop"),
            ("shopee", "Shopee"),
            ("tokopedia", "Tokopedia"),
            ("lazada", "Lazada"),
            ("other", "Other"),
        ],
        string="Marketplace",
        default="tiktok",
        required=True,
        index=True,
    )
    marketplace_order_ref = fields.Char(
        string="Marketplace Order ID",
        index=True,
        help="Original order reference from the marketplace (e.g. TikTok Order ID).",
    )
    courier_name = fields.Char(
        string="Courier / 3PL",
        index=True,
    )
    picking_id = fields.Many2one(
        comodel_name="stock.picking",
        string="Delivery Order",
        ondelete="cascade",
        index=True,
    )
    sale_id = fields.Many2one(
        comodel_name="sale.order",
        string="Sales Order",
        compute="_compute_sale_id",
        store=True,
        readonly=False,
        index=True,
    )
    partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Customer",
        related="picking_id.partner_id",
        store=True,
    )
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        default=lambda self: self.env.company,
        required=True,
        index=True,
    )

    label_url = fields.Char(
        string="Label PDF URL",
        help="Remote URL provided by the marketplace API to download the official shipping label.",
    )
    label_pdf = fields.Binary(
        string="Label PDF",
        attachment=True,
        help="Cached official shipping label PDF.",
    )
    label_filename = fields.Char(
        string="Label Filename",
        compute="_compute_label_filename",
        store=True,
    )

    fetch_state = fields.Selection(
        selection=[
            ("pending", "Pending"),
            ("fetched", "Fetched"),
            ("failed", "Failed"),
        ],
        string="Label Status",
        default="pending",
        required=True,
        index=True,
    )
    fetch_error = fields.Text(
        string="Last Fetch Error",
        readonly=True,
    )

    print_state = fields.Selection(
        selection=[
            ("not_printed", "Not Printed"),
            ("printed", "Printed"),
        ],
        string="Print Status",
        default="not_printed",
        required=True,
        index=True,
    )
    print_count = fields.Integer(
        string="Print Count",
        default=0,
        readonly=True,
    )
    last_printed_date = fields.Datetime(
        string="Last Printed On",
        readonly=True,
    )
    last_printed_uid = fields.Many2one(
        comodel_name="res.users",
        string="Last Printed By",
        readonly=True,
    )
    is_active_waybill = fields.Boolean(
        string="Active Waybill",
        default=True,
        help="Uncheck if this waybill was cancelled or superseded by a new shipment.",
    )

    _waybill_picking_uniq = models.Constraint(
        "unique(waybill_number, picking_id)",
        "Waybill number must be unique per Delivery Order.",
    )

    @api.depends("picking_id", "picking_id.sale_id")
    def _compute_sale_id(self):
        for rec in self:
            if rec.picking_id and rec.picking_id.sale_id:
                rec.sale_id = rec.picking_id.sale_id
            elif not rec.sale_id:
                rec.sale_id = False

    @api.depends("waybill_number")
    def _compute_label_filename(self):
        for rec in self:
            safe_ref = (rec.waybill_number or "waybill").replace("/", "_")
            rec.label_filename = f"{safe_ref}.pdf"

    @api.onchange("label_pdf")
    def _onchange_label_pdf(self):
        for rec in self:
            if rec.label_pdf:
                rec.fetch_state = "fetched"
                rec.fetch_error = False

    def _fetch_label_pdf_content(self):
        """Hook method to download raw PDF bytes for a single waybill.

        Existing marketplace connectors (e.g. TikTok Shop, Shopee) can override
        this method when an API requires signed headers or a special endpoint.
        By default, it performs an HTTP GET request to `label_url`.
        """
        self.ensure_one()
        if not self.label_url:
            raise UserError(_("No Label PDF URL configured for waybill %s.") % self.waybill_number)

        response = requests.get(self.label_url, timeout=20)
        response.raise_for_status()
        content = response.content
        if not content or not content.lstrip().startswith(b"%PDF"):
            raise UserError(
                _("Downloaded content from %s is not a valid PDF file.") % self.label_url
            )
        return content

    def action_fetch_label(self):
        """Fetch and cache the shipping label PDF for selected waybills."""
        for rec in self:
            if rec.label_pdf and rec.fetch_state == "fetched":
                continue
            try:
                pdf_bytes = rec._fetch_label_pdf_content()
                rec.write({
                    "label_pdf": base64.b64encode(pdf_bytes),
                    "fetch_state": "fetched",
                    "fetch_error": False,
                })
            except Exception as exc:
                _logger.warning(
                    "Failed to fetch label PDF for waybill %s: %s",
                    rec.waybill_number,
                    exc,
                )
                rec.write({
                    "fetch_state": "failed",
                    "fetch_error": str(exc),
                })

    def _get_pdf_bytes_for_print(self):
        """Return raw PDF bytes for printing, fetching or generating fallback if needed."""
        self.ensure_one()
        if not self.label_pdf and self.label_url:
            self.action_fetch_label()

        if self.label_pdf:
            return base64.b64decode(self.label_pdf)

        # Fallback: render built-in QWeb A6 thermal label when no marketplace PDF exists
        report = self.env.ref("marketplace_waybill.action_report_waybill_fallback")
        pdf_bytes, _format = report._render_qweb_pdf(report.id, res_ids=self.ids)
        return pdf_bytes

    def _mark_printed(self):
        """Update print tracking metadata after a successful print."""
        now = fields.Datetime.now()
        user_id = self.env.user.id
        for rec in self:
            rec.write({
                "print_state": "printed",
                "print_count": rec.print_count + 1,
                "last_printed_date": now,
                "last_printed_uid": user_id,
            })

    def action_bulk_print(self):
        """Trigger bulk PDF printing, showing confirmation wizard if any were already printed."""
        if not self:
            raise UserError(_("Please select at least one waybill to print."))

        already_printed = self.filtered(lambda w: w.print_count > 0)
        if already_printed:
            wizard = self.env["bulk.print.confirm.wizard"].create({
                "waybill_ids": [fields.Command.set(self.ids)],
            })
            return {
                "name": _("Duplicate Print Confirmation"),
                "type": "ir.actions.act_window",
                "res_model": "bulk.print.confirm.wizard",
                "res_id": wizard.id,
                "view_mode": "form",
                "target": "new",
            }

        return self._get_bulk_print_url_action()

    def _get_bulk_print_url_action(self):
        """Return URL action that streams merged PDF inline for thermal printing."""
        ids_param = ",".join(str(wid) for wid in self.ids)
        return {
            "type": "ir.actions.act_url",
            "url": f"/marketplace_waybill/print_bulk?ids={ids_param}",
            "target": "new",
        }

    @api.model
    def _cron_fetch_pending_labels(self, limit=50):
        """Scheduled job to pre-fetch pending marketplace label PDFs in batches."""
        pending = self.search(
            [
                ("fetch_state", "=", "pending"),
                ("label_url", "!=", False),
                ("is_active_waybill", "=", True),
            ],
            limit=limit,
        )
        if pending:
            _logger.info("Cron fetching %d pending marketplace waybill labels.", len(pending))
            pending.action_fetch_label()
