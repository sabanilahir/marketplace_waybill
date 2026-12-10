# Marketplace Waybill Management (Odoo 19)

Odoo 19 module to manage, cache, and bulk-print shipping labels (resi / waybill) synced from marketplace connectors such as TikTok Shop (`sale_tiktok`), Shopee, Tokopedia, and Lazada.

## Features

- **Dedicated `marketplace.waybill` Model**: Stores waybill numbers, marketplace metadata, cached PDF labels (`attachment=True`), fetch status, and print audit logs without bloating `stock.picking`.
- **Pre-fetch & Caching (`ir.cron`)**: Automatically downloads pending marketplace label PDFs in batches (default every 5 minutes, 50 records per batch).
- **Bulk Print Thermal A6 (`100x150 mm`)**:
  - Select multiple records in **Inventory -> Operations -> Marketplace Waybills** or **Transfers / Pick (`stock.picking`)** and click **Action -> Bulk Print Marketplace Resi (PDF)**.
  - Merges official marketplace PDFs into a single inline PDF stream via `odoo.tools.pdf.merge_pdf()`.
  - Falls back to a built-in QWeb A6 thermal label when only a tracking number is available.
- **Anti-Duplicate Print Guard**: Detects if any selected waybill was already printed (`print_count > 0`) and opens a confirmation wizard allowing **Print Only Unprinted** or **Reprint All Selected**.
- **Built-in TikTok Shop (`sale_tiktok`) Batch Bridge**:
  - **TikTok: Batch Ship Orders**: Runs `tiktok.picking.ship.wizard` (`action_ship_order`) across selected unshipped TikTok Pickings with per-record savepoint isolation (≤ 25 sync, > 25 automatically queued via cron).
  - **TikTok: Batch Download & Print Labels (PDF)**: Syncs missing PDFs via `action_tiktok_sync_pickings()`, caches `tiktok_label_attachment_id` in `marketplace.waybill`, and merges all labels into one A6 PDF.
  - **TikTok: Batch Ship & Print Labels (PDF)**: 1-click flow combining batch ship + label download + merged A6 PDF print.

## Connector Integration Hooks

Your existing marketplace connector can integrate in two simple ways:

### 1. Push waybill data from `stock.picking`
```python
picking.action_sync_or_create_waybill(
    waybill_number="JX1234567890",
    label_url="https://...",
    courier_name="J&T Express",
    marketplace_channel="tiktok",
    marketplace_order_ref="5764829103",
)
```

### 2. Custom authenticated label download
If your marketplace API requires signed headers or a custom endpoint to download the PDF, inherit `marketplace.waybill` and override `_fetch_label_pdf_content(self)`:
```python
class MarketplaceWaybill(models.Model):
    _inherit = "marketplace.waybill"

    def _fetch_label_pdf_content(self):
        self.ensure_one()
        if self.marketplace_channel == "tiktok":
            return self.picking_id._tiktok_download_label_bytes()
        return super()._fetch_label_pdf_content()
```

## Installation & Testing

1. Place `marketplace_waybill` in your Odoo 19 `addons_path` (or add as a Git submodule in Odoo.sh).
2. Update Apps List and install **Marketplace Waybill Management** (`marketplace_waybill`).
3. Run unit tests:
```bash
odoo-bin -d <test_db> -i marketplace_waybill --test-tags marketplace_waybill --stop-after-init
```
