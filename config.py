"""
Column name configuration — edit these to match your actual sheet headers.
Keys are canonical names used by the app; values are lists of possible
header spellings (case-insensitive). First match wins.
"""

SHEET_IDS = [
    "1SaQ5Wb0MkHbHyyvvN5sgAL2HuDJQlg2P",
    "1fHWxZyyHRbjnqQIDSQYX1VW3kaZ-ADPM",
    "1WW2cXv7pAJh-2-bmYbD_W_w6TbKVEJCN",
]

# Which tab (0-indexed) to read from each sheet. None = first tab.
SHEET_TAB_NAMES = [None, None, None]

COLUMN_ALIASES = {
    "date":     ["date", "order date", "transaction date", "invoice date", "วันที่"],
    "customer": ["customer", "customer name", "client", "buyer", "ลูกค้า", "ชื่อลูกค้า"],
    "product":  ["product", "product name", "item", "sku", "description", "สินค้า", "ชื่อสินค้า"],
    "quantity": ["quantity", "qty", "units", "จำนวน"],
    "revenue":  ["revenue", "amount", "total", "sales", "price", "grand total",
                 "net amount", "ยอดขาย", "ยอดรวม", "มูลค่า"],
    "staff":    ["sales rep", "salesperson", "staff", "agent", "employee",
                 "sales staff", "พนักงาน", "พนักงานขาย"],
    "category": ["category", "product category", "type", "หมวดหมู่"],
    "region":   ["region", "area", "territory", "zone", "branch", "สาขา"],
    "status":   ["status", "order status", "สถานะ"],
}

TOP_N = 10          # rows shown in leaderboard tables
CACHE_SECONDS = 300 # how long to cache sheet data server-side
