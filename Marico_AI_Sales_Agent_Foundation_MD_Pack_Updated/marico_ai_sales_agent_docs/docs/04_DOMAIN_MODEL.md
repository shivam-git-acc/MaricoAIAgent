# 04 — Domain Model

## 1. Entities and value objects

### Retailer
- `retailer_id`
- `name`
- `city`, `state`
- `preferred_language`
- `outlet_type`, `segment`
- `distributor_id`
- `synthetic_contact_id`
- `estimated_monthly_sales_inr`

### RetailerPreferences
- `retailer_id`
- `preferred_calling_window`
- `preferred_language`
- `preferred_brands`
- `purchase_frequency_days`
- `typical_order_value_inr`
- `cross_sell_opportunity`
- `do_not_call`

### Product
- `sku_id`
- `brand`
- `product_name`
- `pack_size`
- `category`
- `mrp_inr`
- `distributor_billing_price_inr`
- `selling_unit`
- `moq_units`

### PurchaseRecord
- `transaction_id`
- `retailer_id`
- `sku_id`
- `order_date`
- `last_order_quantity_units`
- `previous_order_quantity_units`
- `average_monthly_quantity_units`
- `days_since_last_order`

### InventorySnapshot
- `distributor_id`
- `sku_id`
- `available_stock_units`
- `stock_status`
- `last_updated`

### ConversationSession
- `session_id`
- `retailer_id`
- `status`
- `language`
- `created_at`, `updated_at`
- `current_order_id` (draft reference if applicable)

### ConversationMessage
- `message_id`
- `session_id`
- `speaker` (`retailer`, `agent`, `system`)
- `content`
- `created_at`
- optional structured metadata

### Order
- `order_id`
- `retailer_id`
- `distributor_id`
- `status` (`DRAFT`, `PENDING_CONFIRMATION`, `SUBMITTED`, `CANCELLED`, `REQUIRES_REVIEW`)
- `items`
- `subtotal_inr`
- `created_at`, `updated_at`, `confirmed_at`, `submitted_at`

### OrderItem
- `sku_id`
- `quantity_units`
- `selling_unit`
- `unit_price_inr`
- `line_total_inr`

### CallbackTask / Escalation
- task ID, retailer ID, session ID, requested time/reason, status, timestamps and context summary.

## 2. Relationships

```text
Retailer 1 --- 1 RetailerPreferences
Retailer 1 --- N PurchaseRecord N --- 1 Product
Retailer 1 --- N ConversationSession
Retailer 1 --- N Order
Distributor 1 --- N InventorySnapshot N --- 1 Product
ConversationSession 1 --- N ConversationMessage
Order 1 --- N OrderItem N --- 1 Product
ConversationSession 1 --- N CallbackTask / Escalation
```

## 3. Data workbook mapping

| Workbook sheet | Domain destination | Key |
|---|---|---|
| Retailer_Master | Retailer | `Retailer_ID` |
| Retailer_Preferences | RetailerPreferences | `Retailer_ID` |
| Product_Master | Product | `SKU_ID` |
| Purchase_History | PurchaseRecord | `Transaction_ID`; join by retailer/SKU |
| Distributor_Inventory | InventorySnapshot | `(Distributor_ID, SKU_ID)` |
| Call_Scenarios | Test fixtures, not live domain data | `Scenario_ID` |

Relationships:
- `Retailer_Master.Distributor_ID` identifies the distributor for inventory lookup.
- `Purchase_History.SKU_ID` joins to `Product_Master.SKU_ID`.
- `Distributor_Inventory` must be queried with both distributor ID and SKU ID.

## 4. Important semantic distinctions

- Purchase history describes distributor-to-retailer orders (secondary sales). It does not reveal consumer sell-through or exact on-shelf stock.
- Inventory is distributor stock, not retailer stock.
- MRP is not the retailer's buying price. Use distributor billing price for order value.
- `Cross_Sell_Opportunity` can encode different opportunity types. Interpret its text rather than assuming every label is cross-sell:
  - replenishment (e.g. Saffola Gold replenishment);
  - cross-sell (different relevant product/category);
  - upsell/trade-up (e.g. smaller to larger pack).
- Preferred brands are an affinity signal, not proof that the retailer needs a product.

## 5. Invariants

- SKU is the unique product identity; product name alone is insufficient where pack variants exist.
- Inventory identity is `(distributor_id, sku_id)`.
- Order line quantity is stored in the product's canonical selling unit.
- Order total = sum of line quantity × distributor billing price.
- No order submission without explicit confirmation.
- Submitted orders are immutable in the MVP; changes create a new draft/amendment flow.
- No normal call initiation when DNC is true.
- A stock snapshot is time-bound; submission must revalidate it.
