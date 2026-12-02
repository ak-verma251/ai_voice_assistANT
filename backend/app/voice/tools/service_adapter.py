"""Authorized HunarLink e-commerce service adapter (zero direct LLM-to-SQL access)."""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import re
import threading
from typing import Any, Dict, List, Optional
import uuid

import httpx

from ..config import VoiceSettings, get_voice_settings


def _norm_alnum(value: str) -> str:
    """Normalize spoken/formatted IDs by stripping spaces, hyphens, and punctuation."""
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())

_CRAFT_CATEGORIES = (
    "Pashmina & Cashmere",
    "Walnut Woodcraft",
    "Kani Jamawar & Sozni",
    "Papier-Mâché",
    "Kashmiri Silk Rugs",
)

_ORDER_STAGES = (
    "Order Confirmed",
    "GI Seal Verified",
    "Packed at Loom",
    "Out for Delivery",
    "Delivered",
)

# Hydrated directly from HunarLink website catalog (`frontend/src/data/products.js`) & craft KB.
_DEFAULT_PRODUCTS: List[Dict[str, Any]] = [
    {
        "id": "hl-waln-001",
        "title": "Hand-Carved Kashmiri Walnut Wood Dowry Chest",
        "category": "Walnut Woodcraft",
        "price": 48500,
        "original_price": 56000,
        "rating": 4.95,
        "reviews_count": 38,
        "gi_certified": True,
        "gi_number": "GI-JK-WNT-1180",
        "cluster": "Anantnag & Srinagar",
        "district": "Anantnag",
        "seller_id": "seller_1",
        "artisan": {
            "name": "Ghulam Mohammad Wani",
            "title": "Master Walnut Artisan • 4th Gen",
            "location": "Anantnag Woodcraft Guild, J&K",
        },
        "description": (
            "Centuries-old Kashmiri walnut wood carving crafted from seasoned Himalayan "
            "Juglans regia wood. Hand-chiseled with traditional grapevines, chinar leaf motifs, "
            "and rosette friezes with zero synthetic varnishes."
        ),
        "specs": {
            "material": "100% Solid Seasoned Himalayan Walnut Wood",
            "finish": "Natural Himalayan Beeswax & Walnut Oil Rub",
            "dimensions": '36" W x 20" D x 22" H',
            "weight": "24.5 kg",
            "gi_seal": "Laser-etched QR Authenticity Token",
        },
        "care_instructions": "Wipe gently with a dry soft cloth; keep away from direct moisture and heat.",
        "stock": 4,
    },
    {
        "id": "hl-waln-002",
        "title": "Openwork Chinar Lattice Walnut Chest",
        "category": "Walnut Woodcraft",
        "price": 14800,
        "original_price": 21500,
        "rating": 4.9,
        "reviews_count": 46,
        "gi_certified": True,
        "gi_number": "GI #JK-WNT-1180",
        "cluster": "Anantnag",
        "district": "Anantnag",
        "seller_id": "seller_1",
        "artisan": {
            "name": "Ghulam Mohammad Wani",
            "title": "Master Walnut Artisan • Anantnag Guild",
            "location": "Anantnag Woodcraft Guild, J&K",
        },
        "description": (
            "Single-block 5-year cured Kashmiri Juglans regia walnut chest chiseled with intricate "
            "Chinar leaf openwork and traditional Jali patterns, finished with natural beeswax."
        ),
        "specs": {
            "material": "Seasoned Juglans Regia Walnut (5-Yr Cured)",
            "dimensions": "42 cm x 26 cm x 22 cm",
            "loom_hours": "220 hours",
            "gi_seal": "Official J&K GI Registry Seal",
        },
        "care_instructions": "Dust with a soft cotton cloth; apply natural walnut oil annually if needed.",
        "stock": 2,
    },
    {
        "id": "hl-pash-002",
        "title": "Heritage Ring Pashmina Shawl (Handspun 100-Count)",
        "category": "Pashmina & Cashmere",
        "price": 36000,
        "original_price": 42000,
        "rating": 4.98,
        "reviews_count": 52,
        "gi_certified": True,
        "gi_number": "GI-JK-PASH-8821",
        "cluster": "Srinagar & Budgam",
        "district": "Srinagar",
        "seller_id": "seller_2",
        "artisan": {
            "name": "Bashir Ahmad Mir",
            "title": "Master Weaver • Srinagar Guild",
            "location": "Downtown Srinagar, J&K",
        },
        "description": (
            "Authentic Changthangi capra hircus down-fleece spun on traditional wooden Charkha (Yender). "
            "Micro-laser GI seal verifies microscopic diameter under 15 microns."
        ),
        "specs": {
            "material": "100% Raw Ladakh Changthangi Pashmina",
            "weave": "Traditional Diamond Chashm-e-Bulbul Weave",
            "dimensions": "200 cm x 100 cm",
            "weight": "185 grams",
            "gi_seal": "Official Craft Development Institute (CDI) QR Tag",
        },
        "care_instructions": "Gentle dry-clean only; fold in breathable unbleached muslin or cotton cloth.",
        "stock": 6,
    },
    {
        "id": "hl-pash-001",
        "title": "Royal Khudrang Pashmina Shawl",
        "category": "Pashmina & Cashmere",
        "price": 1650,
        "original_price": 1990,
        "rating": 4.9,
        "reviews_count": 42,
        "gi_certified": True,
        "gi_number": "GI-JK-PASH-8821",
        "cluster": "Srinagar",
        "district": "Srinagar",
        "seller_id": "seller_2",
        "artisan": {
            "name": "Bashir Ahmad Mir",
            "title": "Master Weaver • Srinagar Guild",
            "location": "Downtown Srinagar, J&K",
        },
        "description": (
            "Unbleached natural Khudrang Ladakhi Changthangi pashmina (14.2 microns) hand-woven "
            "with delicate Sozni hand-embroidered border."
        ),
        "specs": {
            "material": "14.2 Micron Changthangi Fleece • 100% Hand-Spun",
            "dimensions": "205 cm x 102 cm",
            "gi_seal": "Laser QR GI Passport",
        },
        "care_instructions": "Dry-clean gently and store away from direct sunlight in breathable cotton.",
        "stock": 4,
    },
    {
        "id": "hl-pash-003",
        "title": "Natural Ivory Ring Pashmina",
        "category": "Pashmina & Cashmere",
        "price": 1320,
        "original_price": 1650,
        "rating": 4.91,
        "reviews_count": 31,
        "gi_certified": True,
        "gi_number": "GI-JK-PASH-8830",
        "cluster": "Srinagar",
        "district": "Srinagar",
        "seller_id": "seller_2",
        "artisan": {
            "name": "Ustadani Zareena Bano",
            "title": "Master Hand-Spinner • Srinagar Guild",
            "location": "Old Srinagar, J&K",
        },
        "description": "Ultra-fine 13.8-micron ring-test pure Changthangi wool shawl spun by hand.",
        "specs": {
            "material": "13.8 Micron Pure Changthangi Cashmere",
            "dimensions": "200 cm x 90 cm",
            "gi_seal": "Govt. of India GI QR Tag",
        },
        "care_instructions": "Dry-clean only; air lightly after wear and store flat in cotton wrap.",
        "stock": 5,
    },
    {
        "id": "hl-kani-003",
        "title": "Kani Jamawar Imperial Royal Paisley Shawl",
        "category": "Kani Jamawar & Sozni",
        "price": 92000,
        "original_price": 110000,
        "rating": 5.0,
        "reviews_count": 29,
        "gi_certified": True,
        "gi_number": "GI-JK-KANI-3024",
        "cluster": "Kanihama, District Budgam",
        "district": "Budgam",
        "seller_id": "seller_3",
        "artisan": {
            "name": "Abdul Rashid Sheikh",
            "title": "Kani Master Craftsman",
            "location": "Kanihama Craft Cluster, J&K",
        },
        "description": (
            "The crown jewel of Kashmiri textile heritage. Woven over 18 months using centuries-old "
            "wooden Tujis bobbins guided by cryptographic Talim notation."
        ),
        "specs": {
            "material": "Pure Cashmere with Fine Silk Lacing",
            "tujis_count": "Over 800 hand-wound wooden needles used",
            "dimensions": "210 cm x 105 cm",
            "weight": "340 grams",
            "gi_seal": "GI Registry Government of India Registered Tag",
        },
        "care_instructions": "Specialist dry-clean only; refold monthly along alternate creases.",
        "stock": 2,
    },
    {
        "id": "hl-sozn-006",
        "title": "Fine Needlework Sozni Embroidered Cashmere Cape",
        "category": "Kani Jamawar & Sozni",
        "price": 42000,
        "original_price": 49000,
        "rating": 4.92,
        "reviews_count": 31,
        "gi_certified": True,
        "gi_number": "GI-JK-SOZN-7019",
        "cluster": "Budgam & Srinagar",
        "district": "Budgam",
        "seller_id": "seller_6",
        "artisan": {
            "name": "Zahoor Ahmad Bhat",
            "title": "Sozni Master Embroiderer",
            "location": "Budgam Needlecraft Cooperative, J&K",
        },
        "description": (
            "Hand-needle Sozni Suzankari double-sided satin embroidery with silk threads over "
            "hand-woven cashmere fleece, taking up to 4 months of needlecraft."
        ),
        "specs": {
            "material": "Hand-spun Cashmere Base, Pure Silk Floss Thread",
            "technique": "Sozni Suzankari Double-sided Satin Stitch",
            "dimensions": "Free Size / 195 cm length",
            "weight": "220 grams",
            "gi_seal": "Official GI Certified Registry Seal",
        },
        "care_instructions": "Dry-clean gently; store wrapped in breathable muslin cloth.",
        "stock": 5,
    },
    {
        "id": "hl-papr-004",
        "title": "24K Gold-Leaf Naqashi Papier-Mâché Samovar Urn",
        "category": "Papier-Mâché",
        "price": 24500,
        "original_price": 29000,
        "rating": 4.88,
        "reviews_count": 44,
        "gi_certified": True,
        "gi_number": "GI-JK-PAPR-4491",
        "cluster": "Rainawari & Zadibal, Srinagar",
        "district": "Srinagar",
        "seller_id": "seller_4",
        "artisan": {
            "name": "Tariq Ahmad Khan",
            "title": "Master Naqash",
            "location": "Zadibal Artisan Cluster, Srinagar",
        },
        "description": (
            "Traditional Sakhtsazi pressed cotton paper pulp ornamented with fine Naqashi brushwork "
            "and 24-karat pure gold leaf foil."
        ),
        "specs": {
            "material": "Organic Cotton Paper Pulp & Himalayan Natural Clay",
            "paint": "Mineral Pigments & 24K Pure Gold Leaf",
            "height": "18.5 inches",
            "weight": "3.2 kg",
            "gi_seal": "Laser Hologram GI Authenticity Tag",
        },
        "care_instructions": "Dust lightly with a dry microfiber cloth; keep completely dry and away from humidity.",
        "stock": 7,
    },
    {
        "id": "hl-papr-001",
        "title": "Shahi Gulab-dan Papier-Mâché Urn",
        "category": "Papier-Mâché",
        "price": 850,
        "original_price": 990,
        "rating": 4.85,
        "reviews_count": 28,
        "gi_certified": True,
        "gi_number": "GI-JK-PAPR-3109",
        "cluster": "Zadibal & Budgam",
        "district": "Zadibal",
        "seller_id": "seller_4",
        "artisan": {
            "name": "Tariq Ahmad Khan",
            "title": "Master Naqash",
            "location": "Zadibal Artisan Cluster, Srinagar",
        },
        "description": "Hand-molded Sakhta pulp decorative Gulab-dan urn painted with mineral pigments and gold accents.",
        "specs": {
            "material": "Handmade Sakhta Paper Pulp & Mineral Pigments",
            "gi_seal": "Digital GI Craft Passport",
        },
        "care_instructions": "Clean only with a soft dry brush or cloth; never wash with water.",
        "stock": 8,
    },
    {
        "id": "hl-silk-005",
        "title": "Pure Mulberry Silk-on-Silk Hand-Knotted Rug (900 KPSI)",
        "category": "Kashmiri Silk Rugs",
        "price": 145000,
        "original_price": 175000,
        "rating": 5.0,
        "reviews_count": 16,
        "gi_certified": True,
        "gi_number": "GI-JK-CARP-5510",
        "cluster": "Downtown Srinagar & Baramulla",
        "district": "Baramulla",
        "seller_id": "seller_5",
        "artisan": {
            "name": "Manzoor Ahmad Rather",
            "title": "Master Ustad Weaver",
            "location": "Srinagar Carpet Loom Weavers, J&K",
        },
        "description": (
            "Masterwork hand-knotted Kashmiri carpet knotted on vertical high-tension looms using "
            "pure mulberry silk warps and wefts with traditional Mihrab and Gul-e-Bulbul motifs."
        ),
        "specs": {
            "material": "100% Pure Mulberry Fine Silk",
            "knot_density": "Approx 900 Knots Per Square Inch (KPSI)",
            "dimensions": "6 ft x 4 ft (182 cm x 122 cm)",
            "weight": "7.8 kg",
            "gi_seal": "QR Authenticated Silk Mark & GI Certification",
        },
        "care_instructions": "Vacuum gently without beater bar along the pile direction; professional silk rug wash only.",
        "stock": 3,
    },
]

_DEFAULT_USERS: Dict[str, Dict[str, Any]] = {
    "user_1": {
        "user_id": "user_1",
        "first_name": "Priya",
        "last_name": "Sharma",
        "role": "CUSTOMER",
        "city": "New Delhi",
        "bio": "Collector of authentic GI-certified Jammu and Kashmir handicrafts.",
    },
    "user_2": {
        "user_id": "user_2",
        "first_name": "Rohan",
        "last_name": "Mehta",
        "role": "WHOLESALE_BUYER",
        "city": "Mumbai",
        "bio": "Hospitality procurement collector.",
    },
    "seller_user_1": {
        "user_id": "seller_user_1",
        "first_name": "Ghulam Mohammad",
        "last_name": "Wani",
        "role": "SELLER",
        "seller_id": "seller_1",
        "city": "Anantnag, J&K",
        "bio": "4th-generation Master Walnut Artisan at Anantnag Woodcraft Guild.",
    },
    "seller_user_2": {
        "user_id": "seller_user_2",
        "first_name": "Bashir Ahmad",
        "last_name": "Mir",
        "role": "SELLER",
        "seller_id": "seller_2",
        "city": "Srinagar, J&K",
        "bio": "Master Pashmina Weaver at Srinagar Craft Guild.",
    },
}

_DEFAULT_ORDERS: List[Dict[str, Any]] = [
    {
        "id": "HL-ORD-2026-7814",
        "buyer_user_id": "user_1",
        "seller_id": "seller_1",
        "product_id": "hl-waln-001",
        "craft_title": "Hand-Carved Kashmiri Walnut Wood Dowry Chest",
        "gi_tag": "GI-JK-WNT-1180",
        "artisan_name": "Ghulam Mohammad Wani",
        "amount": 48500,
        "payment_method": "UPI Verified Escrow",
        "escrow_status": "HELD_IN_ESCROW",
        "status": "Packed at Loom",
        "stage_index": 2,
        "order_date": "2026-11-20",
        "estimated_delivery": "2026-12-06",
        "tracking": {
            "carrier": "BlueDart Insured Heritage Logistics",
            "tracking_number": "BD-JK-883412",
            "current_hub": "Srinagar Craft Dispatch Hub, J&K",
            "last_update": "Sealed at Anantnag Workshop & GI QR verified for transit.",
        },
    },
    {
        "id": "HL-ORD-2026-7402",
        "buyer_user_id": "user_1",
        "seller_id": "seller_2",
        "product_id": "hl-pash-002",
        "craft_title": "Heritage Ring Pashmina Shawl (Handspun 100-Count)",
        "gi_tag": "GI-JK-PASH-8821",
        "artisan_name": "Bashir Ahmad Mir",
        "amount": 36000,
        "payment_method": "Verify-on-Delivery (COD Escrow)",
        "escrow_status": "RELEASED_TO_ARTISAN",
        "status": "Delivered",
        "stage_index": 4,
        "order_date": "2026-11-04",
        "estimated_delivery": "2026-11-11",
        "tracking": {
            "carrier": "Delhivery Insured White-Glove",
            "tracking_number": "DLV-HL-552109",
            "current_hub": "Safdarjung Enclave, New Delhi",
            "last_update": "Doorstep GI QR scanned and verified; 100% escrow released to artisan.",
        },
    },
    {
        "id": "HL-ORD-2026-9901",
        "buyer_user_id": "user_2",
        "seller_id": "seller_3",
        "product_id": "hl-kani-003",
        "craft_title": "Kani Jamawar Imperial Royal Paisley Shawl",
        "gi_tag": "GI-JK-KANI-3024",
        "artisan_name": "Abdul Rashid Sheikh",
        "amount": 92000,
        "payment_method": "Card Escrow",
        "escrow_status": "HELD_IN_ESCROW",
        "status": "GI Seal Verified",
        "stage_index": 1,
        "order_date": "2026-11-28",
        "estimated_delivery": "2026-12-10",
        "tracking": None,
    },
]

_DEFAULT_SELLERS: Dict[str, Dict[str, Any]] = {
    "seller_1": {
        "seller_id": "seller_1",
        "owner_user_id": "seller_user_1",
        "artisan_name": "Ghulam Mohammad Wani",
        "atelier_name": "Anantnag Walnut Woodcraft Guild",
        "primary_craft": "Walnut Woodcraft",
        "cluster": "Anantnag, J&K",
        "gi_badge": "GI-JK-WNT-1180",
        "commission_rate_pct": 0.0,
        "verification": {
            "status": "VERIFIED_GUILD_MEMBER",
            "geo_verification": "PASSED",
            "material_lab_review": "PASSED",
            "gi_seal_gazette_check": "PASSED",
            "confidence_score": 0.98,
            "verified_since": "2025-11-10",
        },
        "sales_stats": {
            "all_time": {"total_sales_inr": 145500, "units_sold": 5, "direct_payout_pct": 100.0},
            "last_30_days": {"total_sales_inr": 48500, "units_sold": 1, "direct_payout_pct": 100.0},
        },
        "order_stats": {
            "total_orders": 5,
            "pending_dispatches": 1,
            "in_transit": 1,
            "delivered": 3,
            "stage_breakdown": {
                "Order Confirmed": 0,
                "GI Seal Verified": 0,
                "Packed at Loom": 1,
                "Out for Delivery": 1,
                "Delivered": 3,
            },
        },
    },
    "seller_2": {
        "seller_id": "seller_2",
        "owner_user_id": "seller_user_2",
        "artisan_name": "Bashir Ahmad Mir",
        "atelier_name": "Downtown Srinagar Pashmina Loom",
        "primary_craft": "Pashmina & Cashmere",
        "cluster": "Srinagar & Budgam, J&K",
        "gi_badge": "GI-JK-PASH-8821",
        "commission_rate_pct": 0.0,
        "verification": {
            "status": "VERIFIED_GUILD_MEMBER",
            "geo_verification": "PASSED",
            "material_lab_review": "PASSED (14.2µm Changthangi certified)",
            "gi_seal_gazette_check": "PASSED",
            "confidence_score": 0.99,
            "verified_since": "2025-10-02",
        },
        "sales_stats": {
            "all_time": {"total_sales_inr": 218000, "units_sold": 11, "direct_payout_pct": 100.0},
            "last_30_days": {"total_sales_inr": 72000, "units_sold": 2, "direct_payout_pct": 100.0},
        },
        "order_stats": {
            "total_orders": 11,
            "pending_dispatches": 2,
            "in_transit": 1,
            "delivered": 8,
            "stage_breakdown": {
                "Order Confirmed": 1,
                "GI Seal Verified": 1,
                "Packed at Loom": 0,
                "Out for Delivery": 1,
                "Delivered": 8,
            },
        },
    },
}

_DEFAULT_WHOLESALE_LISTINGS: List[Dict[str, Any]] = [
    {
        "id": "ws-01",
        "title": "Corporate Gifting Pashmina Stoles (Bulk Lot)",
        "craft": "Pashmina & Cashmere",
        "cluster": "Downtown Srinagar",
        "target_seller_id": "seller_2",
        "target_artisan": "Bashir Ahmad Mir",
        "gi_number": "GI-JK-PASH-8821",
        "moq": 10,
        "lead_time": "14 - 21 days",
        "tiers": [
            {"min_qty": 10, "max_qty": 24, "range": "10 - 24 units", "unit_price": 16500},
            {"min_qty": 25, "max_qty": 49, "range": "25 - 49 units", "unit_price": 14800},
            {"min_qty": 50, "max_qty": None, "range": "50+ units", "unit_price": 13200},
        ],
    },
    {
        "id": "ws-02",
        "title": "Hand-Carved Walnut Amenity Trays & Tissue Cases",
        "craft": "Walnut Woodcraft",
        "cluster": "Anantnag Guild",
        "target_seller_id": "seller_1",
        "target_artisan": "Ghulam Mohammad Wani",
        "gi_number": "GI-JK-WNT-1180",
        "moq": 15,
        "lead_time": "20 - 30 days",
        "tiers": [
            {"min_qty": 15, "max_qty": 30, "range": "15 - 30 units", "unit_price": 4200},
            {"min_qty": 31, "max_qty": 60, "range": "31 - 60 units", "unit_price": 3750},
            {"min_qty": 61, "max_qty": None, "range": "61+ units", "unit_price": 3400},
        ],
    },
    {
        "id": "ws-03",
        "title": "Gold-Leaf Papier-Mâché Luxury Keepsake Gift Boxes",
        "craft": "Papier-Mâché",
        "cluster": "Zadibal Atelier",
        "target_seller_id": "seller_4",
        "target_artisan": "Tariq Ahmad Khan",
        "gi_number": "GI-JK-PAPR-4491",
        "moq": 20,
        "lead_time": "15 - 25 days",
        "tiers": [
            {"min_qty": 20, "max_qty": 49, "range": "20 - 49 units", "unit_price": 2800},
            {"min_qty": 50, "max_qty": 99, "range": "50 - 99 units", "unit_price": 2450},
            {"min_qty": 100, "max_qty": None, "range": "100+ units", "unit_price": 2100},
        ],
    },
]

_POLICY_DOCS: Dict[str, Dict[str, Any]] = {
    "returns": {
        "topic": "Returns & GI Authenticity Refund Guarantee",
        "summary": (
            "HunarLink provides a 100% Authenticity Refund Guarantee if any craft fails GI Seal or purity "
            "verification, plus a 7-day return window for undamaged handcrafted items returned with "
            "the tamper-proof GI seal tag intact."
        ),
    },
    "cancellation": {
        "topic": "Order Cancellation Policy",
        "summary": (
            "Orders may be cancelled free of charge before Stage 3 (Packed at Loom) and courier dispatch, "
            "with instant HunarLink Escrow refund to your original payment method. Custom bespoke commissions "
            "cannot be cancelled once weaving or carving begins."
        ),
    },
    "escrow": {
        "topic": "HunarLink Escrow & Verify-on-Delivery Payments",
        "summary": (
            "Payments via UPI Escrow, Card Escrow, or Insured Verify-on-Delivery (COD) are held securely "
            "in HunarLink Escrow and released to the artisan only after delivery and doorstep GI QR scan, "
            "with 0% middleman commission."
        ),
    },
    "gi_verification": {
        "topic": "3-Step Jammu & Kashmir GI Verification Process",
        "summary": (
            "Every listing passes 1) Artisan GPS Geo-Verification, 2) Material Purity Lab Review "
            "(such as sub-16 micron Changthangi fleece checks and silk knot density), and 3) Laser QR "
            "Government GI Seal & Digital Craft Passport issuance."
        ),
    },
    "shipping": {
        "topic": "Shipping & 5-Stage Insured Delivery",
        "summary": (
            "All crafts ship in insured heritage packaging across Pan-India and global routes across 5 tracked "
            "stages: Order Confirmed, GI Seal Verified, Packed at Loom, Out for Delivery, and Delivered."
        ),
    },
    "privacy": {
        "topic": "Buyer & Voice Session Privacy",
        "summary": (
            "Personal order records and seller analytics require authenticated login and strict ownership "
            "verification; voice sessions do not store raw audio after transcription."
        ),
    },
}


class HunarLinkServiceAdapter:
    """Authorized HunarLink backend service facade (remote FastAPI HTTP or curated store)."""

    def __init__(self, settings: Optional[VoiceSettings] = None) -> None:
        self._settings = settings or get_voice_settings()
        self._lock = threading.Lock()
        self._http_client: Optional[httpx.AsyncClient] = None

        self._products: List[Dict[str, Any]] = copy.deepcopy(_DEFAULT_PRODUCTS)
        self._orders: List[Dict[str, Any]] = copy.deepcopy(_DEFAULT_ORDERS)
        self._sellers: Dict[str, Dict[str, Any]] = copy.deepcopy(_DEFAULT_SELLERS)
        self._users: Dict[str, Dict[str, Any]] = copy.deepcopy(_DEFAULT_USERS)
        self._wholesale_listings: List[Dict[str, Any]] = copy.deepcopy(_DEFAULT_WHOLESALE_LISTINGS)
        self._wholesale_enquiries: List[Dict[str, Any]] = []
        self._wholesale_drafts: Dict[str, Dict[str, Any]] = {}

    async def _get_remote_client(self) -> Optional[httpx.AsyncClient]:
        base = (self._settings.hunarlink_backend_base_url or "").strip().rstrip("/")
        if not base:
            return None
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(
                base_url=base,
                timeout=self._settings.hunarlink_backend_timeout_sec,
            )
        return self._http_client

    async def aclose(self) -> None:
        if self._http_client is not None and not self._http_client.is_closed:
            await self._http_client.aclose()
        self._http_client = None

    # ------------------------------------------------------------------
    # Customer / Product Operations
    # ------------------------------------------------------------------

    async def search_products(
        self,
        *,
        query: Optional[str] = None,
        category: Optional[str] = None,
        region: Optional[str] = None,
        min_price: Optional[int] = None,
        max_price: Optional[int] = None,
        sort_by: str = "rating_desc",
        limit: int = 5,
    ) -> List[Dict[str, Any]]:
        client = await self._get_remote_client()
        if client is not None:
            try:
                params = {
                    k: v
                    for k, v in {
                        "q": query,
                        "category": category,
                        "region": region,
                        "min_price": min_price,
                        "max_price": max_price,
                        "limit": limit,
                    }.items()
                    if v is not None
                }
                resp = await client.get("/products", params=params)
                if resp.status_code == 200 and isinstance(resp.json(), list):
                    return resp.json()[:limit]
            except Exception:
                pass

        q_tokens = [t for t in (query or "").strip().lower().split() if t]
        cat_clean = (category or "").strip().lower()
        reg_clean = (region or "").strip().lower()

        matches: List[Dict[str, Any]] = []
        with self._lock:
            items = copy.deepcopy(self._products)

        for item in items:
            if cat_clean and cat_clean not in ("all", "all crafts"):
                item_cat = item["category"].lower()
                if cat_clean not in item_cat and item_cat not in cat_clean:
                    continue
            if reg_clean:
                if reg_clean in {"jammu and kashmir", "jammu & kashmir", "j&k", "jk"}:
                    loc_blob = (
                        f"{item.get('cluster', '')} {item.get('district', '')} "
                        f"{item.get('artisan', {}).get('location', '')} jammu and kashmir"
                    ).lower()
                else:
                    loc_blob = (
                        f"{item.get('cluster', '')} {item.get('district', '')} "
                        f"{item.get('artisan', {}).get('location', '')}"
                    ).lower()
                if reg_clean not in loc_blob:
                    continue
            if min_price is not None and item["price"] < min_price:
                continue
            if max_price is not None and item["price"] > max_price:
                continue
            if q_tokens:
                hay = (
                    f"{item['title']} {item['category']} {item['gi_number']} "
                    f"{item['cluster']} {item['district']} {item['artisan']['name']} "
                    f"{item['description']} {' '.join(str(v) for v in item.get('specs', {}).values())}"
                ).lower()
                if not all(tok in hay for tok in q_tokens):
                    continue
            matches.append(item)

        if sort_by == "price_asc":
            matches.sort(key=lambda p: p["price"])
        elif sort_by == "price_desc":
            matches.sort(key=lambda p: p["price"], reverse=True)
        else:
            matches.sort(key=lambda p: (p.get("rating", 0), p.get("reviews_count", 0)), reverse=True)

        return matches[:limit]

    async def get_product_details(
        self,
        *,
        product_id: Optional[str] = None,
        query: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        with self._lock:
            items = copy.deepcopy(self._products)

        if product_id:
            pid_lower = product_id.strip().lower()
            pid_norm = _norm_alnum(product_id)
            for item in items:
                if (
                    item["id"].lower() == pid_lower
                    or item["gi_number"].lower() == pid_lower
                    or (
                        pid_norm
                        and (_norm_alnum(item["id"]) == pid_norm or _norm_alnum(item["gi_number"]) == pid_norm)
                    )
                ):
                    return item

        if query:
            hits = await self.search_products(query=query, limit=1)
            if hits:
                return hits[0]
        return None

    async def get_products_for_comparison(self, product_ids: List[str]) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for raw_ref in product_ids:
            prod = await self.get_product_details(product_id=raw_ref, query=raw_ref)
            if prod and prod["id"] not in seen:
                seen.add(prod["id"])
                results.append(prod)
        return results

    # ------------------------------------------------------------------
    # Customer Orders & Tracking
    # ------------------------------------------------------------------

    async def list_orders_for_buyer(self, buyer_user_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            orders = [
                copy.deepcopy(o)
                for o in self._orders
                if str(o.get("buyer_user_id")) == buyer_user_id
            ]
        return orders

    async def get_order_by_id(self, order_id: str) -> Optional[Dict[str, Any]]:
        clean_id = order_id.strip().upper()
        norm_id = _norm_alnum(order_id)
        with self._lock:
            for o in self._orders:
                if o["id"].upper() == clean_id or (norm_id and _norm_alnum(o["id"]) == norm_id):
                    return copy.deepcopy(o)
            if len(norm_id) >= 4:
                suffix_matches = [o for o in self._orders if _norm_alnum(o["id"]).endswith(norm_id)]
                if len(suffix_matches) == 1:
                    return copy.deepcopy(suffix_matches[0])
        return None

    @staticmethod
    def get_order_stages() -> List[str]:
        return list(_ORDER_STAGES)

    # ------------------------------------------------------------------
    # User & Policies
    # ------------------------------------------------------------------

    async def get_user_profile(self, user_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            user = self._users.get(user_id)
            return copy.deepcopy(user) if user else None

    async def get_policies(self, topic: str = "all") -> Dict[str, Any]:
        clean = (topic or "all").strip().lower()
        if clean == "all":
            return {"policies": copy.deepcopy(_POLICY_DOCS)}
        alias_map = {
            "return": "returns",
            "refund": "returns",
            "refunds": "returns",
            "cancel": "cancellation",
            "cancellations": "cancellation",
            "payment": "escrow",
            "payments": "escrow",
            "cod": "escrow",
            "verify_on_delivery": "escrow",
            "gi": "gi_verification",
            "authenticity": "gi_verification",
            "delivery": "shipping",
        }
        key = alias_map.get(clean, clean)
        if key in _POLICY_DOCS:
            return {"topic": key, **copy.deepcopy(_POLICY_DOCS[key])}
        return {"policies": copy.deepcopy(_POLICY_DOCS)}

    # ------------------------------------------------------------------
    # Artisan / Seller Operations (Strictly Scoped to `seller_id`)
    # ------------------------------------------------------------------

    async def get_seller_profile(self, seller_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            seller = self._sellers.get(seller_id)
            return copy.deepcopy(seller) if seller else None

    async def get_seller_listings(
        self, seller_id: str, *, category: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        cat_clean = (category or "").strip().lower()
        with self._lock:
            listings = [
                copy.deepcopy(p)
                for p in self._products
                if p.get("seller_id") == seller_id
                and (not cat_clean or cat_clean in p["category"].lower())
            ]
        return listings

    async def get_seller_inventory(
        self, seller_id: str, *, low_stock_only: bool = False
    ) -> List[Dict[str, Any]]:
        listings = await self.get_seller_listings(seller_id)
        inventory = [
            {
                "product_id": p["id"],
                "title": p["title"],
                "category": p["category"],
                "gi_number": p["gi_number"],
                "stock": p["stock"],
                "low_stock": p["stock"] <= 3,
                "unit_price_inr": p["price"],
            }
            for p in listings
        ]
        if low_stock_only:
            return [i for i in inventory if i["low_stock"]]
        return inventory

    @staticmethod
    def get_listing_procedures() -> Dict[str, Any]:
        return {
            "portal": "Artisan Loom Fulfillment Portal (/seller/dashboard)",
            "required_steps": [
                "1. Sign in via Artisan Portal (/seller/login) or register with Craft Guild & District.",
                "2. Provide GI Certification (GI Registry ID, live certificate photo, workshop GPS check) or register as Standard Artisan pending lab review.",
                "3. Submit listing details: Craft Title, Guild Category, INR Price, Available Stock, Dimensions/Material specs, and GI Seal #.",
                "4. Publish listing; approved items appear immediately with 0% commission deducted and 100% direct payout via HunarLink Escrow.",
            ],
            "supported_categories": list(_CRAFT_CATEGORIES),
        }

    # ------------------------------------------------------------------
    # Wholesale Operations
    # ------------------------------------------------------------------

    async def search_wholesale_products(
        self,
        *,
        query: Optional[str] = None,
        category: Optional[str] = None,
        max_moq: Optional[int] = None,
        limit: int = 5,
    ) -> List[Dict[str, Any]]:
        q_tokens = [t for t in (query or "").strip().lower().split() if t]
        cat_clean = (category or "").strip().lower()
        with self._lock:
            listings = copy.deepcopy(self._wholesale_listings)

        results: List[Dict[str, Any]] = []
        for ws in listings:
            if cat_clean and cat_clean not in ws["craft"].lower():
                continue
            if max_moq is not None and ws["moq"] > max_moq:
                continue
            if q_tokens:
                hay = f"{ws['id']} {ws['title']} {ws['craft']} {ws['cluster']} {ws['target_artisan']}".lower()
                if not all(tok in hay for tok in q_tokens):
                    continue
            results.append(ws)
        return results[:limit]

    async def get_bulk_product_info(
        self,
        *,
        listing_id: Optional[str] = None,
        product_id: Optional[str] = None,
        quantity: int = 10,
    ) -> Optional[Dict[str, Any]]:
        qty = max(1, int(quantity))
        with self._lock:
            listings = copy.deepcopy(self._wholesale_listings)

        if listing_id:
            clean_lid = listing_id.strip().lower()
            for ws in listings:
                if ws["id"].lower() == clean_lid or clean_lid in ws["title"].lower():
                    unit_price = ws["tiers"][0]["unit_price"]
                    matched_tier = ws["tiers"][0]["range"]
                    for tier in ws["tiers"]:
                        if qty >= tier["min_qty"] and (tier["max_qty"] is None or qty <= tier["max_qty"]):
                            unit_price = tier["unit_price"]
                            matched_tier = tier["range"]
                    moq_met = qty >= ws["moq"]
                    return {
                        **ws,
                        "requested_quantity": qty,
                        "moq_satisfied": moq_met,
                        "applied_tier": matched_tier if moq_met else f"Below MOQ ({ws['moq']} units required)",
                        "estimated_unit_price_inr": unit_price,
                        "estimated_total_inr": unit_price * qty,
                    }

        if product_id:
            prod = await self.get_product_details(product_id=product_id, query=product_id)
            if prod:
                disc = 25 if qty >= 50 else (18 if qty >= 25 else 12)
                retail = int(prod["price"])
                unit_wh = round(retail * (1 - disc / 100.0))
                return {
                    "id": prod["id"],
                    "title": f"{prod['title']} (Wholesale Bulk Lot)",
                    "craft": prod["category"],
                    "cluster": prod["cluster"],
                    "target_artisan": prod["artisan"]["name"],
                    "gi_number": prod["gi_number"],
                    "moq": 10,
                    "lead_time": "14 - 28 days",
                    "tiers": [
                        {"range": "10 - 24 units", "discount_pct": 12},
                        {"range": "25 - 49 units", "discount_pct": 18},
                        {"range": "50+ units", "discount_pct": 25},
                    ],
                    "requested_quantity": qty,
                    "moq_satisfied": qty >= 10,
                    "applied_discount_pct": disc,
                    "estimated_unit_price_inr": unit_wh,
                    "estimated_total_inr": unit_wh * qty,
                }
        return None

    def update_wholesale_draft(self, session_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            draft = dict(self._wholesale_drafts.get(session_id) or {})
            for k, v in updates.items():
                if v is not None and str(v).strip():
                    draft[k] = v
            self._wholesale_drafts[session_id] = draft
            return copy.deepcopy(draft)

    async def create_wholesale_enquiry(
        self,
        *,
        buyer_user_id: str,
        listing_id: str,
        quantity: int,
        organization: str,
        contact_name: str,
        delivery_location: str,
        buyer_role_type: str = "bulk_buyer",
        notes: str = "",
    ) -> Dict[str, Any]:
        quote = await self.get_bulk_product_info(
            listing_id=listing_id,
            product_id=listing_id,
            quantity=quantity,
        )
        if quote is None:
            raise ValueError(f"Wholesale listing '{listing_id}' was not found.")
        moq = int(quote.get("moq", 10))
        if quantity < moq:
            raise ValueError(f"Quantity {quantity} is below MOQ of {moq} units for '{quote['title']}'.")

        rfq_id = f"HL-RFQ-{uuid.uuid4().hex[:8].upper()}"
        routed_to = (
            quote.get("target_artisan", "HunarLink Artisan")
            if buyer_role_type == "bulk_buyer"
            else "HunarLink Admin Desk"
        )
        record = {
            "rfq_id": rfq_id,
            "buyer_user_id": buyer_user_id,
            "listing_id": quote["id"],
            "listing_title": quote["title"],
            "quantity": quantity,
            "moq": moq,
            "estimated_unit_price_inr": quote["estimated_unit_price_inr"],
            "estimated_total_inr": quote["estimated_total_inr"],
            "organization": organization.strip(),
            "contact_name": contact_name.strip(),
            "delivery_location": delivery_location.strip(),
            "buyer_role_type": buyer_role_type,
            "routed_to": routed_to,
            "notes": notes.strip(),
            "status": "SUBMITTED",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        with self._lock:
            self._wholesale_enquiries.append(record)
        return copy.deepcopy(record)

    def get_wholesale_enquiries_for_user(self, user_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            return [
                copy.deepcopy(r)
                for r in self._wholesale_enquiries
                if r.get("buyer_user_id") == user_id
            ]

    def clear_session(self, session_id: str) -> None:
        with self._lock:
            self._wholesale_drafts.pop(session_id, None)
