"""Import the synthetic workbook into PostgreSQL.

Design points worth stating:

* **Excel never reaches runtime.** Application services read repositories only. The
  workbook is an import-time adapter, so swapping it for a distributor feed later
  changes this one file.

* **Re-runnable.** Masters upsert by stable key; history and inventory snapshots are
  replaced wholesale, because they are snapshots rather than an append log. Running the
  import twice leaves the same state as running it once.

* **Rejections are data, not exceptions.** A row with a broken foreign key is recorded
  in the import report and skipped. One bad row should not abandon the other 999, and a
  silent skip is worse than either.

* **The as-of date is derived, not assumed.** Every Purchase_History row is checked for
  ``Order_Date + Days_Since_Last_Order``; if all 1,000 agree the result is reported as
  the dataset's internal today. That is how the 2026-11-20 figure in the configuration
  was established, and the check means a future workbook cannot shift it unnoticed.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import uuid
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import openpyxl
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import StockStatus
from app.domain.exceptions import WorkbookValidationError
from app.domain.value_objects import Money
from app.infrastructure.db.models import (
    ImportRunRow,
    InventoryRow,
    PreferenceRow,
    ProductRow,
    PurchaseHistoryRow,
    RetailerRow,
)

REQUIRED_SHEETS: dict[str, tuple[str, ...]] = {
    "Retailer_Master": (
        "Retailer_ID", "Retailer_Name", "City", "State", "Preferred_Language",
        "Outlet_Type", "Retailer_Segment", "Distributor_ID", "Synthetic_Contact_ID",
        "Estimated_Monthly_Sales_INR",
    ),
    "Product_Master": (
        "SKU_ID", "Brand", "Product_Name", "Pack_Size", "Category", "MRP_INR",
        "Distributor_Billing_Price_INR", "Selling_Unit", "MOQ_Units",
    ),
    "Purchase_History": (
        "Transaction_ID", "Retailer_ID", "SKU_ID", "Order_Date",
        "Last_Order_Quantity_Units", "Previous_Order_Quantity_Units",
        "Average_Monthly_Quantity_Units", "Days_Since_Last_Order",
    ),
    "Distributor_Inventory": (
        "Distributor_ID", "SKU_ID", "Available_Stock_Units", "Stock_Status",
        "Last_Updated",
    ),
    "Retailer_Preferences": (
        "Retailer_ID", "Preferred_Calling_Window", "Preferred_Language",
        "Preferred_Brands", "Purchase_Frequency_Days", "Typical_Order_Value_INR",
        "Cross_Sell_Opportunity", "Do_Not_Call_Flag",
    ),
}

# Scenario definitions are test fixtures, not runtime decision rules. The agent must
# handle these situations from its own logic, not by looking up the expected answer.
FIXTURE_SHEETS = ("Call_Scenarios",)


@dataclass
class ImportReport:
    run_id: str
    source_path: str
    source_sha256: str
    row_counts: dict[str, int] = field(default_factory=dict)
    rejections: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    detected_as_of_date: dt.date | None = None
    as_of_consistent: bool = False
    warnings: list[str] = field(default_factory=list)

    def reject(self, sheet: str, row: int, reason: str, **detail: Any) -> None:
        self.rejections.setdefault(sheet, []).append(
            {"row": row, "reason": reason, **detail}
        )

    @property
    def total_rejected(self) -> int:
        return sum(len(v) for v in self.rejections.values())

    @property
    def ok(self) -> bool:
        return self.total_rejected == 0

    def summary(self) -> str:
        lines = [f"import {self.run_id}  source={Path(self.source_path).name}"]
        for sheet, count in self.row_counts.items():
            rejected = len(self.rejections.get(sheet, []))
            suffix = f"   ({rejected} rejected)" if rejected else ""
            lines.append(f"  {sheet:24} {count:5d} rows{suffix}")
        if self.detected_as_of_date:
            state = "consistent" if self.as_of_consistent else "INCONSISTENT"
            lines.append(
                f"  dataset as-of date      {self.detected_as_of_date}  ({state} "
                f"across all Purchase_History rows)"
            )
        for warning in self.warnings:
            lines.append(f"  warning: {warning}")
        lines.append(f"  status: {'OK' if self.ok else f'{self.total_rejected} rejected'}")
        return "\n".join(lines)


# --- cell coercion ------------------------------------------------------------
def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _int(value: Any, *, field_name: str) -> int:
    text = _text(value)
    if not text:
        raise ValueError(f"{field_name} is blank")
    try:
        return int(float(text))
    except ValueError as error:
        raise ValueError(f"{field_name} is not a number: {text!r}") from error


def _non_negative_int(value: Any, *, field_name: str) -> int:
    parsed = _int(value, field_name=field_name)
    if parsed < 0:
        raise ValueError(f"{field_name} must not be negative, got {parsed}")
    return parsed


def _date(value: Any, *, field_name: str) -> dt.date:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    text = _text(value)
    if not text:
        raise ValueError(f"{field_name} is blank")
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"{field_name} is not a date: {text!r}")


def _bool_flag(value: Any) -> bool:
    return _text(value).lower() in {"yes", "y", "true", "1"}


def _brands(value: Any) -> str:
    parts = [p.strip() for p in _text(value).split(",") if p.strip()]
    return ", ".join(parts)


# --- sheet reading ------------------------------------------------------------
def _read_sheet(
    workbook: openpyxl.Workbook, name: str, required_columns: tuple[str, ...]
) -> list[dict[str, Any]]:
    if name not in workbook.sheetnames:
        raise WorkbookValidationError(f"required sheet {name!r} is missing", sheet=name)
    worksheet = workbook[name]
    rows = list(worksheet.iter_rows(values_only=True))
    if not rows:
        raise WorkbookValidationError(f"sheet {name!r} is empty", sheet=name)

    header = [_text(cell) for cell in rows[0]]
    missing = [column for column in required_columns if column not in header]
    if missing:
        raise WorkbookValidationError(
            f"sheet {name!r} is missing columns: {', '.join(missing)}",
            sheet=name, missing_columns=missing,
        )

    records: list[dict[str, Any]] = []
    for offset, row in enumerate(rows[1:], start=2):
        if all(cell is None or _text(cell) == "" for cell in row):
            continue   # trailing blank rows are common in hand-edited workbooks
        record = dict(zip(header, list(row) + [None] * (len(header) - len(row))))
        record["__row__"] = offset
        records.append(record)
    return records


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


# --- the import ---------------------------------------------------------------
async def import_workbook(
    session: AsyncSession, path: Path, *, replace_snapshots: bool = True
) -> ImportReport:
    path = Path(path)
    if not path.exists():
        raise WorkbookValidationError(f"workbook not found: {path}", path=str(path))

    report = ImportReport(
        run_id=f"imp_{uuid.uuid4().hex[:12]}",
        source_path=str(path),
        source_sha256=_sha256(path),
    )
    run = ImportRunRow(
        run_id=report.run_id, source_path=report.source_path,
        source_sha256=report.source_sha256, status="RUNNING",
    )
    session.add(run)
    await session.flush()

    workbook = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        sheets = {
            name: _read_sheet(workbook, name, columns)
            for name, columns in REQUIRED_SHEETS.items()
        }
    finally:
        workbook.close()

    for fixture in FIXTURE_SHEETS:
        if fixture in sheets:
            report.warnings.append(
                f"{fixture} is a test fixture and is deliberately not imported as "
                f"runtime data"
            )

    product_ids = await _upsert_products(session, sheets["Product_Master"], report)
    retailer_ids = await _upsert_retailers(session, sheets["Retailer_Master"], report)
    await _upsert_preferences(session, sheets["Retailer_Preferences"], retailer_ids, report)
    await _load_purchase_history(
        session, sheets["Purchase_History"], retailer_ids, product_ids, report,
        replace=replace_snapshots,
    )
    await _load_inventory(
        session, sheets["Distributor_Inventory"], product_ids, report,
        replace=replace_snapshots,
    )
    await _check_distributor_coverage(session, report)

    run.status = "OK" if report.ok else "COMPLETED_WITH_REJECTIONS"
    run.row_counts = dict(report.row_counts)
    run.rejections = {k: v for k, v in report.rejections.items()}
    run.detected_as_of_date = report.detected_as_of_date
    run.finished_at = dt.datetime.now(tz=dt.timezone.utc)
    await session.flush()
    return report


async def _upsert_products(
    session: AsyncSession, rows: list[dict[str, Any]], report: ImportReport
) -> set[str]:
    payloads: list[dict[str, Any]] = []
    for row in rows:
        line = row["__row__"]
        try:
            sku_id = _text(row["SKU_ID"])
            if not sku_id:
                raise ValueError("SKU_ID is blank")
            mrp = Money.from_rupees(_text(row["MRP_INR"]))
            billing = Money.from_rupees(_text(row["Distributor_Billing_Price_INR"]))
            if billing.paise <= 0:
                raise ValueError("Distributor_Billing_Price_INR must be positive")
            if billing > mrp:
                report.warnings.append(
                    f"{sku_id}: billing price exceeds MRP, which is commercially odd "
                    f"but not invalid; imported as supplied"
                )
            payloads.append({
                "sku_id": sku_id,
                "brand": _text(row["Brand"]),
                "product_name": _text(row["Product_Name"]),
                "pack_size": _text(row["Pack_Size"]),
                "category": _text(row["Category"]),
                "mrp_paise": mrp.paise,
                "billing_price_paise": billing.paise,
                "selling_unit": _text(row["Selling_Unit"]) or "piece",
                "moq_units": max(_non_negative_int(row["MOQ_Units"], field_name="MOQ_Units"), 1),
            })
        except Exception as error:
            report.reject("Product_Master", line, str(error))

    if payloads:
        statement = pg_insert(ProductRow).values(payloads)
        await session.execute(statement.on_conflict_do_update(
            index_elements=[ProductRow.sku_id],
            set_={
                column: statement.excluded[column]
                for column in (
                    "brand", "product_name", "pack_size", "category", "mrp_paise",
                    "billing_price_paise", "selling_unit", "moq_units",
                )
            },
        ))
    report.row_counts["Product_Master"] = len(payloads)
    return {p["sku_id"] for p in payloads}


async def _upsert_retailers(
    session: AsyncSession, rows: list[dict[str, Any]], report: ImportReport
) -> set[str]:
    payloads: list[dict[str, Any]] = []
    for row in rows:
        line = row["__row__"]
        try:
            retailer_id = _text(row["Retailer_ID"])
            distributor_id = _text(row["Distributor_ID"])
            if not retailer_id:
                raise ValueError("Retailer_ID is blank")
            if not distributor_id:
                raise ValueError("Distributor_ID is blank; stock could not be checked")
            payloads.append({
                "retailer_id": retailer_id,
                "name": _text(row["Retailer_Name"]),
                "city": _text(row["City"]),
                "state": _text(row["State"]),
                "preferred_language": _text(row["Preferred_Language"]) or "Hindi",
                "outlet_type": _text(row["Outlet_Type"]),
                "segment": _text(row["Retailer_Segment"]),
                "distributor_id": distributor_id,
                "synthetic_contact_id": _text(row["Synthetic_Contact_ID"]),
                "estimated_monthly_sales_inr": _non_negative_int(
                    row["Estimated_Monthly_Sales_INR"],
                    field_name="Estimated_Monthly_Sales_INR",
                ),
            })
        except Exception as error:
            report.reject("Retailer_Master", line, str(error))

    if payloads:
        statement = pg_insert(RetailerRow).values(payloads)
        await session.execute(statement.on_conflict_do_update(
            index_elements=[RetailerRow.retailer_id],
            set_={
                column: statement.excluded[column]
                for column in (
                    "name", "city", "state", "preferred_language", "outlet_type",
                    "segment", "distributor_id", "synthetic_contact_id",
                    "estimated_monthly_sales_inr",
                )
            },
        ))
    report.row_counts["Retailer_Master"] = len(payloads)
    return {r["retailer_id"] for r in payloads}


async def _upsert_preferences(
    session: AsyncSession, rows: list[dict[str, Any]], retailer_ids: set[str],
    report: ImportReport,
) -> None:
    payloads: list[dict[str, Any]] = []
    for row in rows:
        line = row["__row__"]
        try:
            retailer_id = _text(row["Retailer_ID"])
            if retailer_id not in retailer_ids:
                raise ValueError(f"Retailer_ID {retailer_id!r} is not in Retailer_Master")
            frequency = _int(row["Purchase_Frequency_Days"],
                             field_name="Purchase_Frequency_Days")
            if frequency <= 0:
                raise ValueError("Purchase_Frequency_Days must be positive")
            payloads.append({
                "retailer_id": retailer_id,
                "preferred_calling_window": _text(row["Preferred_Calling_Window"]) or None,
                "preferred_language": _text(row["Preferred_Language"]) or "Hindi",
                "preferred_brands": _brands(row["Preferred_Brands"]),
                "purchase_frequency_days": frequency,
                "typical_order_value_inr": _non_negative_int(
                    row["Typical_Order_Value_INR"], field_name="Typical_Order_Value_INR"
                ),
                "cross_sell_opportunity_raw": _text(row["Cross_Sell_Opportunity"]),
                "do_not_call": _bool_flag(row["Do_Not_Call_Flag"]),
            })
        except Exception as error:
            report.reject("Retailer_Preferences", line, str(error))

    if payloads:
        statement = pg_insert(PreferenceRow).values(payloads)
        await session.execute(statement.on_conflict_do_update(
            index_elements=[PreferenceRow.retailer_id],
            set_={
                column: statement.excluded[column]
                for column in (
                    "preferred_calling_window", "preferred_language", "preferred_brands",
                    "purchase_frequency_days", "typical_order_value_inr",
                    "cross_sell_opportunity_raw", "do_not_call",
                )
            },
        ))
    report.row_counts["Retailer_Preferences"] = len(payloads)

    missing = retailer_ids - {p["retailer_id"] for p in payloads}
    if missing:
        report.warnings.append(
            f"{len(missing)} retailers have no preference row; DNC defaults to callable "
            f"for them: {', '.join(sorted(missing)[:5])}"
        )


async def _load_purchase_history(
    session: AsyncSession, rows: list[dict[str, Any]], retailer_ids: set[str],
    product_ids: set[str], report: ImportReport, *, replace: bool,
) -> None:
    if replace:
        await session.execute(delete(PurchaseHistoryRow))

    payloads: list[dict[str, Any]] = []
    as_of_dates: Counter[dt.date] = Counter()
    seen_pairs: set[tuple[str, str]] = set()

    for row in rows:
        line = row["__row__"]
        try:
            retailer_id = _text(row["Retailer_ID"])
            sku_id = _text(row["SKU_ID"])
            if retailer_id not in retailer_ids:
                raise ValueError(f"Retailer_ID {retailer_id!r} is not in Retailer_Master")
            if sku_id not in product_ids:
                raise ValueError(f"SKU_ID {sku_id!r} is not in Product_Master")
            if (retailer_id, sku_id) in seen_pairs:
                raise ValueError(
                    f"duplicate ({retailer_id}, {sku_id}); purchase history holds one "
                    f"standing position per retailer-SKU"
                )
            seen_pairs.add((retailer_id, sku_id))

            order_date = _date(row["Order_Date"], field_name="Order_Date")
            days_since = _non_negative_int(
                row["Days_Since_Last_Order"], field_name="Days_Since_Last_Order"
            )
            as_of_dates[order_date + dt.timedelta(days=days_since)] += 1

            payloads.append({
                "transaction_id": _text(row["Transaction_ID"]),
                "retailer_id": retailer_id,
                "sku_id": sku_id,
                "order_date": order_date,
                "last_order_quantity_units": _non_negative_int(
                    row["Last_Order_Quantity_Units"],
                    field_name="Last_Order_Quantity_Units",
                ),
                "previous_order_quantity_units": _non_negative_int(
                    row["Previous_Order_Quantity_Units"],
                    field_name="Previous_Order_Quantity_Units",
                ),
                "average_monthly_quantity_units": _non_negative_int(
                    row["Average_Monthly_Quantity_Units"],
                    field_name="Average_Monthly_Quantity_Units",
                ),
                "days_since_last_order": days_since,
            })
        except Exception as error:
            report.reject("Purchase_History", line, str(error))

    if payloads:
        await session.execute(pg_insert(PurchaseHistoryRow).values(payloads))
    report.row_counts["Purchase_History"] = len(payloads)

    if as_of_dates:
        detected, count = as_of_dates.most_common(1)[0]
        report.detected_as_of_date = detected
        report.as_of_consistent = len(as_of_dates) == 1
        if not report.as_of_consistent:
            report.warnings.append(
                f"Purchase_History implies several as-of dates ({len(as_of_dates)} "
                f"distinct); {detected} covers {count} of {len(payloads)} rows. "
                f"Reorder-due calculations assume a single dataset today."
            )


async def _load_inventory(
    session: AsyncSession, rows: list[dict[str, Any]], product_ids: set[str],
    report: ImportReport, *, replace: bool,
) -> None:
    if replace:
        await session.execute(delete(InventoryRow))

    payloads: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        line = row["__row__"]
        try:
            distributor_id = _text(row["Distributor_ID"])
            sku_id = _text(row["SKU_ID"])
            if not distributor_id:
                raise ValueError("Distributor_ID is blank")
            if sku_id not in product_ids:
                raise ValueError(f"SKU_ID {sku_id!r} is not in Product_Master")
            if (distributor_id, sku_id) in seen:
                raise ValueError(
                    f"duplicate snapshot for ({distributor_id}, {sku_id}); inventory "
                    f"identity is the pair"
                )
            seen.add((distributor_id, sku_id))

            units = _non_negative_int(
                row["Available_Stock_Units"], field_name="Available_Stock_Units"
            )
            status = StockStatus.parse(_text(row["Stock_Status"]))
            if status is StockStatus.UNKNOWN:
                raise ValueError(f"unrecognised Stock_Status {_text(row['Stock_Status'])!r}")
            # Reconcile a contradictory row rather than importing a lie: a status of
            # Available with zero units would otherwise pass the orderable check and
            # then fail at submission.
            if units == 0 and status is not StockStatus.OUT_OF_STOCK:
                report.warnings.append(
                    f"{distributor_id}/{sku_id}: zero units with status "
                    f"{status.value}; treated as OUT_OF_STOCK"
                )
                status = StockStatus.OUT_OF_STOCK
            if units > 0 and status is StockStatus.OUT_OF_STOCK:
                report.warnings.append(
                    f"{distributor_id}/{sku_id}: {units} units with status OUT_OF_STOCK; "
                    f"status kept, so the SKU is not offered"
                )

            payloads.append({
                "distributor_id": distributor_id,
                "sku_id": sku_id,
                "available_stock_units": units,
                "stock_status": status.value,
                "last_updated": _date(row["Last_Updated"], field_name="Last_Updated"),
            })
        except Exception as error:
            report.reject("Distributor_Inventory", line, str(error))

    if payloads:
        await session.execute(pg_insert(InventoryRow).values(payloads))
    report.row_counts["Distributor_Inventory"] = len(payloads)


async def _check_distributor_coverage(session: AsyncSession, report: ImportReport) -> None:
    """Every retailer's mapped distributor must have inventory, or stock questions for
    that retailer can never be answered."""
    mapped = set(
        (await session.execute(select(RetailerRow.distributor_id).distinct())).scalars()
    )
    stocked = set(
        (await session.execute(select(InventoryRow.distributor_id).distinct())).scalars()
    )
    uncovered = mapped - stocked
    if uncovered:
        report.warnings.append(
            f"{len(uncovered)} distributors are mapped to retailers but have no "
            f"inventory rows: {', '.join(sorted(uncovered))}"
        )
