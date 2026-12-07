import logging

from odoo import http
from odoo.http import request
from odoo.tools import pdf

_logger = logging.getLogger(__name__)


class MarketplaceWaybillController(http.Controller):
    @http.route("/marketplace_waybill/print_bulk", type="http", auth="user")
    def print_bulk_waybills(self, ids="", **kwargs):
        """Merge selected waybill PDFs into a single stream and return inline."""
        id_list = []
        for raw_id in (ids or "").split(","):
            raw_id = raw_id.strip()
            if raw_id.isdigit():
                id_list.append(int(raw_id))

        if not id_list:
            return request.not_found()

        waybills = request.env["marketplace.waybill"].browse(id_list).exists()
        if not waybills:
            return request.not_found()

        # Check read access explicitly
        waybills.check_access("read")

        pdf_streams = []
        printed_waybills = request.env["marketplace.waybill"]
        for waybill in waybills:
            try:
                pdf_bytes = waybill._get_pdf_bytes_for_print()
                if pdf_bytes:
                    pdf_streams.append(pdf_bytes)
                    printed_waybills |= waybill
            except Exception as exc:
                _logger.warning(
                    "Skipping waybill %s during bulk print due to error: %s",
                    waybill.waybill_number,
                    exc,
                )

        if not pdf_streams:
            return request.make_response(
                "No valid shipping label PDFs could be generated for the selected waybills.",
                status=400,
                headers=[("Content-Type", "text/plain")],
            )

        merged_pdf = pdf_streams[0] if len(pdf_streams) == 1 else pdf.merge_pdf(pdf_streams)
        printed_waybills._mark_printed()

        headers = [
            ("Content-Type", "application/pdf"),
            ("Content-Length", str(len(merged_pdf))),
            ("Content-Disposition", 'inline; filename="marketplace_waybills_bulk.pdf"'),
        ]
        return request.make_response(merged_pdf, headers=headers)
