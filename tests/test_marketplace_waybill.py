import base64
from unittest.mock import MagicMock, patch

from odoo.exceptions import UserError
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
            "waybill_channel": "tiktok",
            "waybill_order_ref": "TT-2026-0001",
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

    def test_04_tiktok_connector_guard_when_absent(self):
        if "tiktok.picking.ship.wizard" not in self.env:
            with self.assertRaises(UserError):
                self.picking.action_tiktok_batch_ship()

    def test_05_tiktok_attachment_sync_and_batch_print(self):
        attachment = self.env["ir.attachment"].create({
            "name": "TikTok_Shop_Label_17915447324315.pdf",
            "datas": base64.b64encode(MINIMAL_PDF),
            "mimetype": "application/pdf",
            "res_model": "stock.picking",
            "res_id": self.picking.id,
        })
        PickingModel = type(self.picking)
        with patch.object(PickingModel, "_check_tiktok_connector_available", return_value=None), \
             patch.object(PickingModel, "tiktok_order_ref", "587708247345825573", create=True), \
             patch.object(PickingModel, "tiktok_packing_ref", "1222496384855279397", create=True), \
             patch.object(PickingModel, "tiktok_label_attachment_id", attachment, create=True):
            action = self.picking.action_tiktok_batch_download_and_print()

        self.assertEqual(action["type"], "ir.actions.act_url")
        self.assertIn("/marketplace_waybill/print_bulk?ids=", action["url"])
        self.assertTrue(self.picking.primary_waybill_id)
        self.assertEqual(self.picking.primary_waybill_id.waybill_number, "1222496384855279397")
        self.assertEqual(self.picking.primary_waybill_id.fetch_state, "fetched")

    def test_06_tiktok_batch_ship_savepoint_isolation(self):
        picking2 = self.picking.copy({"waybill_order_ref": "TT-2026-0002"})
        PickingModel = type(self.picking)

        def fake_ship(rec):
            if rec.id == picking2.id:
                raise UserError("Simulated TikTok API failure")

        with patch.object(PickingModel, "tiktok_order_ref", "587708247345825573", create=True), \
             patch.object(PickingModel, "tiktok_delivery_status", "pending", create=True), \
             patch.object(PickingModel, "_execute_tiktok_ship_single", fake_ship):
            succeeded, failed = (self.picking | picking2)._run_tiktok_batch_ship()

        self.assertEqual(succeeded, self.picking)
        self.assertEqual(failed, picking2)
        self.assertFalse(self.picking.tiktok_bulk_ship_error)
        self.assertIn("Simulated TikTok API failure", picking2.tiktok_bulk_ship_error)
