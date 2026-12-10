import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

TIKTOK_SYNC_BATCH_LIMIT = 25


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
    tiktok_bulk_ship_queued = fields.Boolean(
        string="TikTok Ship Queued",
        default=False,
        index=True,
        copy=False,
    )
    tiktok_bulk_ship_error = fields.Text(
        string="TikTok Last Error",
        readonly=True,
        copy=False,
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

        # Auto-create waybill records from TikTok attachment or carrier_tracking_ref
        for picking in self:
            if not picking.primary_waybill_id:
                synced = picking._sync_tiktok_waybill_from_attachment()
                if synced:
                    waybills |= synced
                elif getattr(picking, "carrier_tracking_ref", False):
                    waybills |= picking.action_sync_or_create_waybill()

        if not waybills:
            raise UserError(
                _("No marketplace waybills or tracking numbers found on the selected Delivery Orders.")
            )
        return waybills.action_bulk_print()

    def _sync_tiktok_waybill_from_attachment(self):
        """Create or update a marketplace.waybill record from sale_tiktok's label attachment."""
        self.ensure_one()
        attachment = getattr(self, "tiktok_label_attachment_id", False)
        if not attachment or not attachment.datas:
            return self.env["marketplace.waybill"]

        waybill_no = (
            getattr(self, "carrier_tracking_ref", False)
            or getattr(self, "tiktok_packing_ref", False)
            or getattr(self, "tiktok_order_ref", False)
            or self.name
        )
        order_ref = getattr(self, "tiktok_order_ref", False) or self.waybill_order_ref
        courier = (
            self.carrier_id.name
            if "carrier_id" in self._fields and self.carrier_id
            else False
        )
        return self.action_sync_or_create_waybill(
            waybill_number=waybill_no,
            label_pdf=attachment.datas,
            courier_name=courier,
            marketplace_channel="tiktok",
            marketplace_order_ref=order_ref,
        )

    def _check_tiktok_connector_available(self):
        """Ensure the Odoo TikTok Shop connector (`sale_tiktok`) fields/methods exist."""
        if (
            "tiktok.picking.ship.wizard" not in self.env
            or not hasattr(self, "action_tiktok_ship_order")
            or not hasattr(self, "action_tiktok_sync_pickings")
        ):
            raise UserError(
                _(
                    "TikTok Shop Connector (sale_tiktok) is not installed or its expected "
                    "methods (action_tiktok_ship_order / action_tiktok_sync_pickings) were not found."
                )
            )

    def _execute_tiktok_ship_single(self):
        """Execute TikTok 'Ship on TikTok' wizard flow for a single picking."""
        self.ensure_one()
        Wizard = self.env["tiktok.picking.ship.wizard"]
        res = self.action_tiktok_ship_order()
        if isinstance(res, dict) and res.get("res_model") == "tiktok.picking.ship.wizard":
            if res.get("res_id"):
                wiz = Wizard.browse(res["res_id"])
            else:
                ctx = dict(res.get("context") or {})
                ctx.update({
                    "active_model": "stock.picking",
                    "active_ids": [self.id],
                    "active_id": self.id,
                })
                wiz = Wizard.with_context(ctx).create({})
            wiz.action_ship_order()

    def _run_tiktok_batch_ship(self):
        """Run TikTok Ship Order across pickings with per-record savepoint isolation."""
        succeeded = self.env["stock.picking"]
        failed = self.env["stock.picking"]

        for picking in self:
            if not getattr(picking, "tiktok_order_ref", False):
                continue
            if getattr(picking, "tiktok_delivery_status", False) == "confirmed":
                picking.write({"tiktok_bulk_ship_queued": False, "tiktok_bulk_ship_error": False})
                succeeded |= picking
                continue
            try:
                with self.env.cr.savepoint():
                    picking._execute_tiktok_ship_single()
                picking.write({"tiktok_bulk_ship_queued": False, "tiktok_bulk_ship_error": False})
                succeeded |= picking
            except Exception as exc:
                _logger.warning("TikTok batch ship failed for picking %s: %s", picking.name, exc)
                picking.write({
                    "tiktok_bulk_ship_queued": False,
                    "tiktok_bulk_ship_error": str(exc),
                })
                picking.message_post(body=_("TikTok Batch Ship failed: %s", str(exc)))
                failed |= picking

        return succeeded, failed

    def _run_tiktok_fetch_labels(self):
        """Download TikTok PDF labels via action_tiktok_sync_pickings and cache in marketplace.waybill."""
        waybills = self.env["marketplace.waybill"]
        failed = self.env["stock.picking"]

        for picking in self:
            if not getattr(picking, "tiktok_order_ref", False) and not picking.primary_waybill_id:
                continue
            try:
                with self.env.cr.savepoint():
                    attachment = getattr(picking, "tiktok_label_attachment_id", False)
                    if not attachment and hasattr(picking, "action_tiktok_sync_pickings"):
                        picking.action_tiktok_sync_pickings()
                    waybill = picking._sync_tiktok_waybill_from_attachment()
                    if not waybill and picking.primary_waybill_id:
                        waybill = picking.primary_waybill_id
                    if waybill:
                        waybills |= waybill
                    else:
                        failed |= picking
            except Exception as exc:
                _logger.warning("TikTok label sync failed for picking %s: %s", picking.name, exc)
                picking.write({"tiktok_bulk_ship_error": str(exc)})
                picking.message_post(body=_("TikTok Label Sync failed: %s", str(exc)))
                failed |= picking

        return waybills, failed

    def action_tiktok_batch_ship(self):
        """Action: Batch Ship selected TikTok pickings (sync <= 25, queued cron > 25)."""
        self._check_tiktok_connector_available()
        eligible = self.filtered(
            lambda p: getattr(p, "tiktok_order_ref", False)
            and getattr(p, "tiktok_delivery_status", False) != "confirmed"
        )
        if not eligible:
            raise UserError(_("No unshipped TikTok orders found in the selected transfers."))

        if len(eligible) > TIKTOK_SYNC_BATCH_LIMIT:
            eligible.write({"tiktok_bulk_ship_queued": True, "tiktok_bulk_ship_error": False})
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("TikTok Batch Ship Queued"),
                    "message": _(
                        "%d TikTok orders queued for background shipping (processed in batches of 20 every minute).",
                        len(eligible),
                    ),
                    "type": "info",
                    "sticky": False,
                    "next": {"type": "ir.actions.client", "tag": "soft_reload"},
                },
            }

        succeeded, failed = eligible._run_tiktok_batch_ship()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("TikTok Batch Ship Completed"),
                "message": _(
                    "%(ok)d succeeded, %(err)d failed.",
                    ok=len(succeeded),
                    err=len(failed),
                ),
                "type": "warning" if failed else "success",
                "sticky": bool(failed),
                "next": {"type": "ir.actions.client", "tag": "soft_reload"},
            },
        }

    def action_tiktok_batch_download_and_print(self):
        """Action: Fetch TikTok labels if missing, cache in marketplace.waybill, and merge PDF for bulk print."""
        self._check_tiktok_connector_available()
        if len(self) > TIKTOK_SYNC_BATCH_LIMIT * 2:
            # Allow larger print sets when attachments are already downloaded, warn only if many need API sync
            unsynced = self.filtered(
                lambda p: getattr(p, "tiktok_order_ref", False)
                and not getattr(p, "tiktok_label_attachment_id", False)
            )
            if len(unsynced) > TIKTOK_SYNC_BATCH_LIMIT:
                raise UserError(
                    _(
                        "More than %d selected orders still need to download labels from TikTok API. "
                        "Please select up to %d unsynced orders per batch to avoid timeout.",
                        TIKTOK_SYNC_BATCH_LIMIT,
                        TIKTOK_SYNC_BATCH_LIMIT,
                    )
                )

        waybills, _failed = self._run_tiktok_fetch_labels()
        if not waybills:
            raise UserError(
                _("No TikTok shipping labels could be retrieved for the selected transfers.")
            )
        return waybills.action_bulk_print()

    def action_tiktok_batch_ship_and_print(self):
        """Action: 1-Click Batch Ship in TikTok, fetch PDF labels, and merge into 1 A6 PDF."""
        self._check_tiktok_connector_available()
        tiktok_pickings = self.filtered(lambda p: getattr(p, "tiktok_order_ref", False))
        if not tiktok_pickings:
            raise UserError(_("No TikTok orders found in the selected transfers."))

        unshipped = tiktok_pickings.filtered(
            lambda p: getattr(p, "tiktok_delivery_status", False) != "confirmed"
        )
        if len(unshipped) > TIKTOK_SYNC_BATCH_LIMIT:
            unshipped.write({"tiktok_bulk_ship_queued": True, "tiktok_bulk_ship_error": False})
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("TikTok Batch Ship Queued"),
                    "message": _(
                        "%d unshipped TikTok orders were queued for background shipping and label sync. "
                        "Once completed, use 'Batch Download & Print Labels' or Marketplace Waybills to print.",
                        len(unshipped),
                    ),
                    "type": "info",
                    "sticky": False,
                    "next": {"type": "ir.actions.client", "tag": "soft_reload"},
                },
            }

        if unshipped:
            unshipped._run_tiktok_batch_ship()

        waybills, _failed = tiktok_pickings._run_tiktok_fetch_labels()
        if not waybills:
            raise UserError(
                _("TikTok ship ran, but no shipping labels were ready yet. Check chatter/errors on the transfers.")
            )
        return waybills.action_bulk_print()

    @api.model
    def _cron_process_tiktok_ship_queue(self, limit=20):
        """Scheduled job to process queued TikTok bulk shipments and pre-fetch their labels."""
        queued = self.search([("tiktok_bulk_ship_queued", "=", True)], limit=limit)
        if not queued:
            return
        _logger.info("Cron processing %d queued TikTok bulk ship pickings.", len(queued))
        succeeded, _failed = queued._run_tiktok_batch_ship()
        if succeeded:
            succeeded._run_tiktok_fetch_labels()
