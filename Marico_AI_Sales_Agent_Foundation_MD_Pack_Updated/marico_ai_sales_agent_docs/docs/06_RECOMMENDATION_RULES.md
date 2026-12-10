# 06 — Initial Recommendation Rules

## 1. Design choice

Start with transparent, deterministic rules. The synthetic workbook is small and does not provide enough outcome labels to train a reliable recommender. Keep recommendation generation in a dedicated `RecommendationService`, independent of the LLM.

Return at most 2–3 suggestions initially. Each suggestion must include its type, reason codes, explanation and stock information.

## 2. Candidate types

Keep three distinct types:

1. **REPLENISHMENT:** a SKU the retailer has bought before and may be approaching its usual reorder time.
2. **CROSS_SELL:** a relevant product the retailer does not regularly buy, selected using explicit opportunity and brand/category affinity.
3. **TRADE_UP:** a larger pack or higher-value variant of a product the retailer already buys, when it makes sense.

Do not mislabel a preference note such as “Saffola Gold replenishment” as cross-sell.

## 3. Inputs

### Purchase_History
- `Last_Order_Quantity_Units`
- `Previous_Order_Quantity_Units`
- `Average_Monthly_Quantity_Units`
- `Days_Since_Last_Order`
- `SKU_ID`, `Retailer_ID`

### Retailer_Preferences
- `Purchase_Frequency_Days`
- `Preferred_Brands`
- `Cross_Sell_Opportunity`
- `Typical_Order_Value_INR`
- `Do_Not_Call_Flag`

### Product_Master
- SKU, brand, product name, pack size, category, selling unit, MOQ and distributor billing price.

### Retailer_Master + Distributor_Inventory
- retailer's mapped `Distributor_ID`;
- stock for `(Distributor_ID, SKU_ID)`;
- inventory snapshot timestamp/status.

## 4. Replenishment baseline

For each previously purchased SKU:

```text
due_ratio = Days_Since_Last_Order / max(Purchase_Frequency_Days, 1)
```

Interpretation for a simple initial rule:
- `due_ratio < 0.70`: not yet due; usually do not prioritize.
- `0.70 <= due_ratio < 1.00`: approaching usual reorder interval.
- `1.00 <= due_ratio <= 1.50`: likely due; prioritize asking about replenishment.
- `due_ratio > 1.50`: overdue relative to historical interval; ask gently, do not assume stockout.

Use historical quantities to provide context:
- last order quantity;
- previous order quantity;
- average monthly quantity.

Do not automatically set the requested order quantity equal to average monthly quantity. Ask what the retailer needs. The dataset does not reveal current retailer stock or consumer sell-through.

## 5. Cross-sell and trade-up baseline

- Parse `Cross_Sell_Opportunity` into a typed opportunity category.
- If it says `No clear opportunity`, do not invent a cross-sell.
- Use `Preferred_Brands` as a ranking signal, not as a standalone reason to push every product from those brands.
- Prefer products not already purchased regularly, unless there is a clear variant/pack opportunity.
- For trade-up, map same product family/category to a larger pack and explain the pack difference.
- Avoid recommending the same SKU as both replenishment and cross-sell.
- Ask permission before introducing a new-product pitch if the conversation context suggests the retailer has sufficient stock or is not actively seeking more products.

## 6. Inventory filter

Before displaying a candidate as orderable:
1. Resolve retailer's distributor.
2. Fetch the matching distributor/SKU stock.
3. Remove or mark unavailable if stock is zero/status unavailable.
4. Show stock freshness timestamp.
5. Do not claim guaranteed availability beyond the snapshot; revalidate at order submission.

## 7. Explainable ranking

A simple first scoring model can be:

```text
replenishment_score =
    0.50 * due_score
  + 0.25 * normalized_historical_demand
  + 0.15 * recency_confidence
  + 0.10 * stock_availability_score
```

For cross-sell/trade-up:

```text
opportunity_score =
    0.35 * explicit_opportunity_match
  + 0.25 * brand_affinity
  + 0.20 * category_relevance
  + 0.10 * not_regularly_purchased
  + 0.10 * stock_availability_score
```

These weights are initial engineering assumptions, not empirically validated coefficients. Keep them in configuration so they can be tuned. Normalize each feature to `[0, 1]`. If a feature is unavailable, do not silently treat missing as a strong positive; either redistribute weights over available signals or reduce confidence.

## 8. Guardrails

- DNC is an eligibility gate, not a score.
- Inventory availability is a hard filter for an immediate order suggestion, not merely a ranking boost.
- Typical order value is context only, not a hard cap.
- Never tell the retailer their shelf is empty based only on distributor purchase history.
- Never invent margin/profit claims. The workbook has MRP and distributor billing price, but does not necessarily provide retailer resale realization, schemes, taxes or costs.
- Recommendations are suggestions; retailer choice controls the order.
