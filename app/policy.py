"""Every business rule that the API enforces and the wiki describes.

tests/test_wiki.py checks these values against the wiki. Change both together.
All money is in whole rupees, and prices include GST.
"""

from datetime import timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
DISPATCH_CUTOFF_HOUR = 14

CATEGORIES = {
    "seeds": "Seeds",
    "fertilisers": "Fertilisers and soil health",
    "crop-protection": "Crop protection",
    "tools": "Farm tools",
    "irrigation": "Irrigation",
    "grains-pulses": "Grains and pulses",
    "spices": "Spices",
    "fresh-produce": "Fresh produce",
    "livestock-feed": "Livestock feed",
}

# Orders
MIN_ORDER = 199
CANCEL_FEE_AFTER_PACKING = 50
MIN_SHELF_LIFE_LEFT = 0.25  # share of shelf life left at dispatch

# Shipping
SHIPPING_SLABS = [(5, 49), (25, 99), (100, 249)]  # (up to kg, fee)
SHIPPING_PER_KG_ABOVE_SLABS = 2.5
REMOTE_SURCHARGE = 150
FREE_SHIPPING_MIN = 1499
FREE_SHIPPING_MAX_KG = 25

# Longest matching pincode prefix wins.
WAREHOUSE_BY_PREFIX = {
    "1": "LKO", "2": "LKO", "7": "LKO", "8": "LKO",
    "3": "IDR", "45": "IDR", "46": "IDR", "47": "IDR", "48": "IDR", "49": "IDR",
    "4": "NSK",
    "5": "GNT", "6": "GNT",
}
LOCAL_PREFIX = {"LKO": "226", "IDR": "452", "NSK": "422", "GNT": "522"}
REMOTE_PREFIXES = ("18", "19", "744", "78", "79")
REMOTE_BLOCKED = {"crop-protection", "fresh-produce"}  # not delivered to remote zones
DELIVERY_DAYS = {"local": 1, "regional": 3, "national": 6, "remote": 8}

# Payments
COD_MAX = 10000
COD_FEE = 40
REFUND_DAYS = {"upi": 3, "card": 7, "netbanking": 5, "cod": 5, "credit": 1}  # business days
CREDIT_DAYS = 30

# Coupons
COUPONS = {
    "RABI10": {"percent": 10, "cap": 300, "min": 999, "category": "seeds", "months": (10, 11, 12)},
    "KHARIF10": {"percent": 10, "cap": 300, "min": 999, "category": "seeds", "months": (5, 6, 7, 8)},
    "FIRST100": {"flat": 100, "min": 499, "first_order": True},
    "BULK5": {"percent": 5, "cap": 5000, "min": 25000, "business": True},
}

# Kisan Points: 1 point is worth 1 rupee
POINTS_RUPEES = 100  # spend that earns one point
POINTS_MULTIPLIER = {"beej": 1, "paudha": 1.5, "vriksh": 2}
POINTS_MIN_REDEEM = 100
POINTS_MAX_SHARE = 0.20

# Returns. None means a change-of-mind return is not accepted.
RETURN_DAYS = {
    "seeds": 7, "fertilisers": 7, "crop-protection": None, "tools": 15, "irrigation": 15,
    "grains-pulses": 7, "spices": 7, "fresh-produce": None, "livestock-feed": 7,
}
CLAIM_HOURS = 48
CLAIM_HOURS_FRESH = 24
RETURN_PICKUP_FEE = 99

# Replenishment
REORDER_TARGET_MULTIPLE = 2
