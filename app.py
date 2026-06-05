"""Flask dashboard — joins 3 sheets and computes sales metrics."""

from flask import Flask, render_template, jsonify
from sheets import load_sheets, clear_cache
from config import TOP_N
import pandas as pd

app = Flask(__name__)


def to_num(series: pd.Series) -> pd.Series:
    return pd.to_numeric(
        series.astype(str).str.replace(r"[^\d.\-]", "", regex=True),
        errors="coerce"
    ).fillna(0)


def build_master(customers: pd.DataFrame, order_items: pd.DataFrame, orders: pd.DataFrame) -> dict:
    """Join the 3 tables and compute all metrics."""

    # ── Normalise column names (strip whitespace) ───────────────────────────
    customers.columns   = customers.columns.str.strip()
    order_items.columns = order_items.columns.str.strip()
    orders.columns      = orders.columns.str.strip()

    # ── Numeric coercions ───────────────────────────────────────────────────
    for col in ["Quantity", "Unit_Price", "Discount_Amount", "Item_Total"]:
        if col in order_items.columns:
            order_items[col] = to_num(order_items[col])

    for col in ["Total_Amount", "Net_Total"]:
        if col in orders.columns:
            orders[col] = to_num(orders[col])

    # Use Total_Amount as the order-level revenue
    orders["_order_revenue"] = orders["Total_Amount"] if "Total_Amount" in orders.columns else 0

    # ── Customer display name ────────────────────────────────────────────────
    if "FirstName" in customers.columns and "LastName" in customers.columns:
        customers["_name"] = (customers["FirstName"].str.strip() + " " +
                              customers["LastName"].str.strip()).str.strip()
    elif "Restaurant_Name" in customers.columns:
        customers["_name"] = customers["Restaurant_Name"]
    else:
        customers["_name"] = customers.iloc[:, 0]

    # ── Join orders ↔ customers ──────────────────────────────────────────────
    orders_with_cust = orders.merge(
        customers[["Customer_ID", "_name", "Restaurant_Name", "Channel", "RestaurantType"]],
        on="Customer_ID", how="left"
    ) if "Customer_ID" in orders.columns and "Customer_ID" in customers.columns else orders

    # ── Join order_items ↔ orders ────────────────────────────────────────────
    items_full = order_items.merge(
        orders_with_cust[["Order_ID", "Order_Date", "Customer_ID", "_name",
                           "Restaurant_Name", "Staff_ID", "_order_revenue",
                           "Channel", "RestaurantType"]],
        on="Order_ID", how="left"
    ) if "Order_ID" in order_items.columns and "Order_ID" in orders.columns else order_items

    # ── Parse dates ──────────────────────────────────────────────────────────
    if "Order_Date" in orders_with_cust.columns:
        orders_with_cust["_date"] = pd.to_datetime(
            orders_with_cust["Order_Date"], errors="coerce"
        )
        orders_with_cust["_ym"] = orders_with_cust["_date"].dt.to_period("M").astype(str)

    # ════════════════════════════════════════════════════════════════════════
    # METRICS
    # ════════════════════════════════════════════════════════════════════════
    out = {}

    # ── KPIs ─────────────────────────────────────────────────────────────────
    total_revenue  = float(orders_with_cust["_order_revenue"].sum()) if "_order_revenue" in orders_with_cust else 0
    total_orders   = len(orders)
    unique_customers = orders_with_cust["Customer_ID"].nunique() if "Customer_ID" in orders_with_cust else 0
    avg_order      = total_revenue / total_orders if total_orders else 0
    total_items    = int(order_items["Quantity"].sum()) if "Quantity" in order_items.columns else 0

    # ── Monthly trend ────────────────────────────────────────────────────────
    monthly = []
    mom_growth = None
    if "_ym" in orders_with_cust.columns:
        mo = (
            orders_with_cust[orders_with_cust["_ym"] != "NaT"]
            .groupby("_ym")
            .agg(revenue=("_order_revenue", "sum"), orders=("Order_ID", "count"))
            .reset_index()
            .rename(columns={"_ym": "month"})
            .sort_values("month")
        )
        monthly = mo.to_dict(orient="records")
        if len(monthly) >= 2:
            last, prev = monthly[-1]["revenue"], monthly[-2]["revenue"]
            mom_growth = round((last - prev) / prev * 100, 1) if prev else None

    out["monthly_trend"] = monthly

    # ── Top Customers (by total order revenue) ────────────────────────────────
    top_customers = []
    if "_name" in orders_with_cust.columns:
        tc = (
            orders_with_cust
            .groupby(["Customer_ID", "_name", "Restaurant_Name"])
            .agg(revenue=("_order_revenue", "sum"), orders=("Order_ID", "count"))
            .reset_index()
            .nlargest(TOP_N, "revenue")
        )
        tc["display"] = tc["Restaurant_Name"].where(
            tc["Restaurant_Name"].notna() & (tc["Restaurant_Name"] != ""),
            tc["_name"]
        )
        top_customers = tc[["display", "revenue", "orders"]].rename(
            columns={"display": "name"}
        ).to_dict(orient="records")
    out["top_customers"] = top_customers

    # ── Best Selling Products ────────────────────────────────────────────────
    top_products = []
    if "Product_Name" in order_items.columns and "Item_Total" in order_items.columns:
        tp = (
            order_items
            .groupby("Product_Name")
            .agg(revenue=("Item_Total", "sum"), quantity=("Quantity", "sum"))
            .reset_index()
            .nlargest(TOP_N, "revenue")
            .rename(columns={"Product_Name": "name"})
        )
        top_products = tp.to_dict(orient="records")
    out["top_products"] = top_products

    # ── Top Sales Staff ──────────────────────────────────────────────────────
    top_staff = []
    if "Staff_ID" in orders_with_cust.columns:
        ts = (
            orders_with_cust
            .groupby("Staff_ID")
            .agg(revenue=("_order_revenue", "sum"), orders=("Order_ID", "count"))
            .reset_index()
            .nlargest(TOP_N, "revenue")
            .rename(columns={"Staff_ID": "name"})
        )
        top_staff = ts.to_dict(orient="records")
    out["top_staff"] = top_staff

    # ── Revenue by Channel ───────────────────────────────────────────────────
    channel_breakdown = []
    if "Channel" in orders_with_cust.columns:
        ch = (
            orders_with_cust[orders_with_cust["Channel"].str.strip() != ""]
            .groupby("Channel")["_order_revenue"]
            .sum()
            .reset_index()
            .rename(columns={"Channel": "category", "_order_revenue": "revenue"})
            .nlargest(8, "revenue")
        )
        channel_breakdown = ch.to_dict(orient="records")
    out["category_breakdown"] = channel_breakdown

    # ── Revenue by Restaurant Type ────────────────────────────────────────────
    region_breakdown = []
    if "RestaurantType" in orders_with_cust.columns:
        rt = (
            orders_with_cust[orders_with_cust["RestaurantType"].str.strip() != ""]
            .groupby("RestaurantType")["_order_revenue"]
            .sum()
            .reset_index()
            .rename(columns={"RestaurantType": "region", "_order_revenue": "revenue"})
            .nlargest(8, "revenue")
        )
        region_breakdown = rt.to_dict(orient="records")
    out["region_breakdown"] = region_breakdown

    # ── Product revenue mix (doughnut) ────────────────────────────────────────
    status_breakdown = []
    if "Product_Name" in order_items.columns and "Item_Total" in order_items.columns:
        top5 = order_items.nlargest(5, "Item_Total") if len(order_items) else order_items
        prod_mix = (
            order_items
            .groupby("Product_Name")["Item_Total"]
            .sum()
            .nlargest(6)
            .reset_index()
        )
        prod_mix.columns = ["status", "revenue"]
        prod_mix["count"] = (
            order_items.groupby("Product_Name")["Quantity"]
            .sum()
            .reindex(prod_mix["status"])
            .values
        )
        status_breakdown = prod_mix.to_dict(orient="records")
    out["status_breakdown"] = status_breakdown

    out["kpis"] = {
        "total_revenue":    total_revenue,
        "total_orders":     total_orders,
        "unique_customers": int(unique_customers),
        "avg_order_value":  round(avg_order, 2),
        "mom_growth":       mom_growth,
        "total_items":      total_items,
    }

    return out


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/metrics")
def metrics():
    try:
        customers, order_items, orders = load_sheets()
        data = build_master(customers, order_items, orders)
        return jsonify(data)
    except FileNotFoundError:
        return jsonify({"error": "service_account.json not found."}), 500
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"error": str(e)}), 500


@app.route("/api/refresh", methods=["POST"])
def refresh():
    clear_cache()
    return jsonify({"status": "cache cleared"})


if __name__ == "__main__":
    app.run(debug=True, port=5000)
