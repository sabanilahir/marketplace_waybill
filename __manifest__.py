{
    "name": "Marketplace Waybill Management",
    "version": "19.0.1.0.0",
    "category": "Inventory/Delivery",
    "summary": "Manage, cache, and bulk print marketplace shipping labels (TikTok Shop, Shopee, etc.)",
    "description": """
Marketplace Waybill Management
==============================
Manage shipping labels (resi / waybill) synced from marketplace connectors such as TikTok Shop:
- Dedicated marketplace.waybill model linked to stock.picking and sale.order
- Automatic & on-demand PDF label fetching and filestore caching
- Bulk print merged A6 (100x150mm) thermal PDF directly from Delivery Orders or Waybill list
- Print counter, audit trail, and anti-duplicate reprint confirmation wizard
- Fallback QWeb A6 thermal label when only tracking number is available
    """,
    "author": "Sabanilahir",
    "website": "https://github.com/sabanilahir/marketplace_waybill",
    "depends": ["sale_stock", "stock"],
    "data": [
        "security/ir.model.access.csv",
        "data/report_paperformat.xml",
        "data/ir_cron_data.xml",
        "report/waybill_fallback_template.xml",
        "wizard/bulk_print_confirm_wizard_views.xml",
        "views/marketplace_waybill_views.xml",
        "views/stock_picking_views.xml",
        "views/menu_views.xml",
    ],
    "installable": True,
    "application": False,
    "license": "LGPL-3",
}
