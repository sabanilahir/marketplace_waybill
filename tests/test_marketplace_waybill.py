import base64
from unittest.mock import MagicMock, patch

from odoo.tests.common import TransactionCase, tagged

MINIMAL_PDF = (
    b"%PDF-1.4\n"
    b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
    b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
    b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 283 425] >> endobj\n"
    b"xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n"
    b"0000000058 00000 n \n0000000115 00000 n \n"
    b"trailer << /Size 4 /Root 1 0 R >>\nstartxref\n190\n%%EOF\n"
)


@tagged("post_install", "-at_install", "marketplace_waybill")
class TestMarketplaceWaybill(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env["res.partner"].create({"name": "TikTok Customer"})
        cls.picking_type_out = cls.env.ref("stock.picking_type_out")
        cls.picking = cls.env["stock.picking"].create({
            "partner_id": cls.partner.id,
            "picking_type_id": cls.picking_type_out.id,
            "location_id": cls.picking_type_out.default_location_src_id.id,
            "location_dest_id": cls.env.ref("stock.stock_location_customers").id,
            "marketplace_channel": "tiktok",
            "marketplace_order_ref": "TT-2026-0001",
        })

    def test_01_sync_waybill_from_picking(self):
        waybill = self.picking.action_sync_or_create_waybill(
            waybill_number="JX999000111",
            label_url="https://example.com/label.pdf",
            courier_name="J&T Express",
        )
        self.assertEqual(waybill.waybill_number, "JX999000111")
        self.assertEqual(waybill.marketplace_channel, "tiktok")
        self.assertEqual(self.picking.primary_waybill_id, waybill)

    def test_02_fetch_label_pdf_mocked(self):
        waybill = self.picking.action_sync_or_create_waybill(
            waybill_number="JX999000222",
            label_url="https://example.com/label.pdf",
        )
        mock_response = MagicMock()
        mock_response.content = MINIMAL_PDF
        mock_response.raise_for_status.return_value = None

        with patch("odoo.addons.marketplace_waybill.models.marketplace_waybill.requests.get", return_value=mock_response):
            waybill.action_fetch_label()

        self.assertEqual(waybill.fetch_state, "fetched")
        self.assertEqual(base64.b64decode(waybill.label_pdf), MINIMAL_PDF)

    def test_03_duplicate_print_wizard(self):
        w1 = self.env["marketplace.waybill"].create({
            "waybill_number": "JX-UNPRINTED",
            "marketplace_channel": "tiktok",
            "label_pdf": base64.b64encode(MINIMAL_PDF),
            "fetch_state": "fetched",
        })
        w2 = self.env["marketplace.waybill"].create({
            "waybill_number": "JX-PRINTED",
            "marketplace_channel": "tiktok",
            "label_pdf": base64.b64encode(MINIMAL_PDF),
            "fetch_state": "fetched",
        })
        w2._mark_printed()

        action = (w1 | w2).action_bulk_print()
        self.assertEqual(action.get("res_model"), "bulk.print.confirm.wizard")
        wizard = self.env["bulk.print.confirm.wizard"].browse(action["res_id"])
        self.assertEqual(wizard.total_count, 2)
        self.assertEqual(wizard.unprinted_count, 1)
        self.assertEqual(wizard.already_printed_count, 1)

        unprinted_action = wizard.action_print_unprinted_only()
        self.assertEqual(unprinted_action["type"], "ir.actions.act_url")
        self.assertIn(str(w1.id), unprinted_action["url"])
        self.assertNotIn(str(w2.id), unprinted_action["url"])
