from odoo import _, api, fields, models
from odoo.exceptions import UserError


class StockPicking(models.Model):
    _inherit = "stock.picking"

    waybill_ids = fields.One2many(
        comodel_name="marketplace.waybill",
        inverse_name="picking_id",
        string="Marketplace Waybills",
    )
    primary_waybill_id = fields.Many2one(
        comodel_name="marketplace.waybill",
        string="Active Waybill",
        compute="_compute_primary_waybill",
        store=True,
    )
    waybill_channel = fields.Selection(
        selection=[
            ("tiktok", "TikTok Shop"),
            ("shopee", "Shopee"),
            ("tokopedia", "Tokopedia"),
            ("lazada", "Lazada"),
            ("other", "Other"),
        ],
        string="Marketplace",
        index=True,
    )
    waybill_order_ref = fields.Char(
        string="Marketplace Order ID",
        index=True,
    )
    waybill_print_state = fields.Selection(
        related="primary_waybill_id.print_state",
        string="Waybill Print Status",
        store=True,
    )
    waybill_print_count = fields.Integer(
        related="primary_waybill_id.print_count",
        string="Waybill Print Count",
        store=True,
    )

    @api.depends("waybill_ids", "waybill_ids.is_active_waybill")
    def _compute_primary_waybill(self):
        for picking in self:
            active_waybills = picking.waybill_ids.filtered("is_active_waybill")
            picking.primary_waybill_id = active_waybills[:1] or picking.waybill_ids[:1]

    def action_sync_or_create_waybill(
        self,
        waybill_number=None,
        label_url=None,
        label_pdf=None,
        courier_name=None,
        marketplace_channel=None,
        marketplace_order_ref=None,
    ):
        """Helper hook for marketplace connectors to register or update a waybill on this picking."""
        self.ensure_one()
        waybill_no = waybill_number or getattr(self, "carrier_tracking_ref", False)
        if not waybill_no:
            return self.env["marketplace.waybill"]

        Waybill = self.env["marketplace.waybill"]
        existing = Waybill.search(
            [("picking_id", "=", self.id), ("waybill_number", "=", waybill_no)],
            limit=1,
        )
        vals = {
            "waybill_number": waybill_no,
            "picking_id": self.id,
            "sale_id": self.sale_id.id if self.sale_id else False,
            "company_id": self.company_id.id,
            "marketplace_channel": marketplace_channel or self.waybill_channel or "tiktok",
            "marketplace_order_ref": marketplace_order_ref or self.waybill_order_ref,
            "courier_name": courier_name or (self.carrier_id.name if "carrier_id" in self._fields and self.carrier_id else False),
        }
        if label_url:
            vals["label_url"] = label_url
        if label_pdf:
            vals["label_pdf"] = label_pdf
            vals["fetch_state"] = "fetched"
            vals["fetch_error"] = False

        if existing:
            existing.write(vals)
            return existing

        # Deactivate older waybills on the same picking before creating a new active one
        self.waybill_ids.filtered("is_active_waybill").write({"is_active_waybill": False})
        return Waybill.create(vals)

    def action_bulk_print_waybill(self):
        """Bulk print marketplace waybills directly from selected Delivery Orders."""
        waybills = self.mapped("primary_waybill_id").filtered(lambda w: w.exists())

        # Auto-create waybill records from carrier_tracking_ref if connector only filled tracking ref
        missing_pickings = self.filtered(
            lambda p: not p.primary_waybill_id and getattr(p, "carrier_tracking_ref", False)
        )
        for picking in missing_pickings:
            waybills |= picking.action_sync_or_create_waybill()

        if not waybills:
            raise UserError(
                _("No marketplace waybills or tracking numbers found on the selected Delivery Orders.")
            )
        return waybills.action_bulk_print()
