from odoo import fields, models


class SaleOrder(models.Model):
    _inherit = "sale.order"

    marketplace_channel = fields.Selection(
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
    marketplace_order_ref = fields.Char(
        string="Marketplace Order ID",
        index=True,
    )

    def _prepare_procurement_values(self, group_id=False):
        """Propagate marketplace metadata to stock moves/pickings when SO is confirmed."""
        vals = super()._prepare_procurement_values(group_id=group_id)
        return vals

    def action_confirm(self):
        res = super().action_confirm()
        for order in self:
            if order.marketplace_channel or order.marketplace_order_ref:
                order.picking_ids.write({
                    "marketplace_channel": order.marketplace_channel,
                    "marketplace_order_ref": order.marketplace_order_ref,
                })
        return res
