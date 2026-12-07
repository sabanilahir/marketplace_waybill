from odoo import _, api, fields, models
from odoo.exceptions import UserError


class BulkPrintConfirmWizard(models.TransientModel):
    _name = "bulk.print.confirm.wizard"
    _description = "Bulk Print Duplicate Waybill Confirmation"

    waybill_ids = fields.Many2many(
        comodel_name="marketplace.waybill",
        string="Selected Waybills",
    )
    total_count = fields.Integer(
        string="Total Selected",
        compute="_compute_counts",
    )
    unprinted_count = fields.Integer(
        string="Not Printed Yet",
        compute="_compute_counts",
    )
    already_printed_count = fields.Integer(
        string="Already Printed",
        compute="_compute_counts",
    )

    @api.depends("waybill_ids", "waybill_ids.print_count")
    def _compute_counts(self):
        for wizard in self:
            total = len(wizard.waybill_ids)
            already = len(wizard.waybill_ids.filtered(lambda w: w.print_count > 0))
            wizard.total_count = total
            wizard.already_printed_count = already
            wizard.unprinted_count = total - already

    def action_print_unprinted_only(self):
        self.ensure_one()
        to_print = self.waybill_ids.filtered(lambda w: w.print_count == 0)
        if not to_print:
            raise UserError(_("All selected waybills have already been printed."))
        return to_print._get_bulk_print_url_action()

    def action_reprint_all(self):
        self.ensure_one()
        if not self.waybill_ids:
            raise UserError(_("No waybills selected."))
        return self.waybill_ids._get_bulk_print_url_action()
