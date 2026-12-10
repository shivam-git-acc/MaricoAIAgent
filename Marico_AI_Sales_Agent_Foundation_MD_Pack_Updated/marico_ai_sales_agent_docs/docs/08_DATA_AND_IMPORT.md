# 08 — Data Import and Persistence

## 1. Workbook sheets

The provided workbook contains:
- `README`
- `Retailer_Master`
- `Product_Master`
- `Purchase_History`
- `Distributor_Inventory`
- `Retailer_Preferences`
- `Call_Scenarios`

Treat all records as synthetic and illustrative.

## 2. Import design

Create a one-time/re-runnable importer:
- validate required sheets and columns;
- normalize blank values and types;
- validate foreign keys;
- upsert master records by stable keys;
- replace or version snapshot/history data according to a documented policy;
- produce an import report with row counts, rejected rows and validation errors.

Do not make application services read Excel directly. Import Excel into repositories/database; all runtime reads go through repository interfaces.

## 3. Initial relational schema

Suggested tables:
- `retailers`
- `retailer_preferences`
- `products`
- `purchase_history`
- `inventory_snapshots`
- `conversation_sessions`
- `conversation_messages`
- `orders`
- `order_items`
- `callback_tasks`
- `escalations`

Indexes:
- `retailers(retailer_id)`
- `products(sku_id)`
- `purchase_history(retailer_id, sku_id)`
- `inventory_snapshots(distributor_id, sku_id)`
- `orders(retailer_id, created_at)`
- `conversation_messages(session_id, created_at)`

## 4. Data validation

- Ensure `Retailer_ID` exists for every preference and purchase-history row.
- Ensure `SKU_ID` exists for purchase history and inventory.
- Ensure retailer distributor mapping exists before inventory lookup.
- Validate nonnegative quantities and prices.
- Validate selling units and pack-size values.
- Preserve `Last_Updated` for inventory freshness.
- Preserve source IDs for traceability.

## 5. Important assumptions

- Purchase history is distributor-to-retailer order history; it is not point-of-sale consumer sales.
- Inventory is distributor stock snapshot, not retailer shelf stock.
- `Distributor_Billing_Price_INR` is the illustrative retailer buying price for order-value calculations.
- MRP is reference information.
- No supplier margin, retailer margin or scheme should be inferred unless the source provides it.
- `Call_Scenarios` are test fixtures, not runtime decision rules.
