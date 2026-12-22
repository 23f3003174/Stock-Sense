from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


class SendOtpRequest(BaseModel):
    phone: str = Field(..., min_length=10, max_length=15)
    language: Literal["hi", "en", "mr", "ta"] = "hi"


class VerifyOtpRequest(BaseModel):
    phone: str
    otp: str
    language: Literal["hi", "en", "mr", "ta"] = "hi"


class ShopSetupRequest(BaseModel):
    user_id: Optional[int] = None  # ignored: the shop is always the logged-in owner's
    owner_name: str = Field(..., min_length=1)
    language: Literal["hi", "en", "mr", "ta"] = "hi"
    shop_name: str = Field(..., min_length=1)
    shop_type: Literal["pharmacy", "vet", "kirana", "vendor"] = "pharmacy"
    # 0,0 = location not shared, so no weather advice (never another city's weather)
    lat: float = Field(0, ge=-90, le=90)
    lng: float = Field(0, ge=-180, le=180)
    address: str = ""
    consent_shared_model: bool = True
    consent_analytics: bool = True
    default_return_window_days: int = 90


class SupplierCreate(BaseModel):
    shop_id: int = 1
    name: str
    phone: str = ""
    return_window_days: int = Field(90, ge=0, le=365)


class SupplierUpdate(BaseModel):
    name: Optional[str] = None
    phone: Optional[str] = None
    return_window_days: Optional[int] = Field(None, ge=0, le=365)


class ProductBatchCreate(BaseModel):
    shop_id: int = 1
    product_name: str = Field(..., min_length=1)
    # Use-based category (e.g. "Fever & Pain"). Leave blank to auto-detect from the name.
    category: str = ""
    unit: str = "strip"
    barcode: str = ""
    mrp: float = Field(0, ge=0, le=10_000_000)
    shelf_life_days: int = Field(365, ge=1)
    pack_size: int = Field(1, ge=1)
    supplier_name: str = "Gupta Pharma"
    batch_no: str = ""
    # Required for medicines. For vegetable vendors and kirana stores it may be left
    # blank: the expiry is then set from the item's usual shelf life.
    expiry_date: str = ""
    qty: float = Field(..., gt=0, le=1_000_000)
    purchase_price: float = Field(0, ge=0, le=10_000_000)


class SaleLineItem(BaseModel):
    product_id: int
    qty: float = Field(..., gt=0, le=1_000_000)
    unit_price: Optional[float] = Field(None, ge=0, le=10_000_000)


class SaleCreateRequest(BaseModel):
    shop_id: int = 1
    items: list[SaleLineItem]
    date: Optional[str] = None


class UnmetRequestCreate(BaseModel):
    shop_id: int = 1
    item_text: str = Field(..., min_length=1)
    product_id: Optional[int] = None


class VoiceParseRequest(BaseModel):
    shop_id: int = 1
    transcript: str = Field(..., min_length=1)


class BillParseRequest(BaseModel):
    shop_id: int = 1
    raw_text: str = Field(..., min_length=1)


class BillConfirmItem(BaseModel):
    product_name: str
    # Use-based category (e.g. "Fever & Pain"). Leave blank to auto-detect from the name.
    category: str = ""
    unit: str = "strip"
    batch_no: str = ""
    expiry_date: str = ""
    qty: float = Field(..., gt=0, le=1_000_000)
    purchase_price: float = Field(0, ge=0, le=10_000_000)
    mrp: float = Field(0, ge=0, le=10_000_000)


class BillConfirmRequest(BaseModel):
    shop_id: int = 1
    supplier_name: str
    invoice_no: str = ""
    date: Optional[str] = None
    items: list[BillConfirmItem]


class ReturnClaimCreate(BaseModel):
    shop_id: int = 1
    supplier_id: int
    batch_ids: list[int]
    mark_returned: bool = False


class BuySuggestionAction(BaseModel):
    status: Literal["accepted", "edited", "ignored"]
    edited_qty: Optional[float] = Field(None, ge=0)


class PricePointCreate(BaseModel):
    item_name: str
    category: str = "Vegetables"
    unit: str = "kg"
    location: str = "Jaipur"
    price: float = Field(..., gt=0)
    source: str = "Owner Bill"


class SyncAction(BaseModel):
    client_id: str
    action_type: Literal["add_batch", "record_sale", "unmet_request", "buy_action", "wastage"]
    payload: dict


class SyncBatchRequest(BaseModel):
    shop_id: int = 1
    actions: list[SyncAction]


class WastageCreate(BaseModel):
    shop_id: int = 1
    product_id: int
    qty: float = Field(..., gt=0, le=1_000_000)
    reason: Literal["spoiled", "expired", "damaged", "other"] = "spoiled"
    date: Optional[str] = None


class LocationUpdate(BaseModel):
    lat: float = Field(..., ge=-90, le=90)
    lng: float = Field(..., ge=-180, le=180)


class PriceUpdate(BaseModel):
    price: float = Field(..., gt=0, le=1_000_000)


class PlanActionCreate(BaseModel):
    kind: str = Field(..., min_length=1, max_length=40)
    items: list[str] = Field(..., min_length=1, max_length=500)
    status: Literal["done", "dismissed"]


class LoginRequest(BaseModel):
    phone: str = Field(..., min_length=10, max_length=15)
    pin: str = Field(..., min_length=4, max_length=6, pattern=r"^\d+$")


class RegisterRequest(BaseModel):
    phone: str = Field(..., min_length=10, max_length=15)
    pin: str = Field(..., min_length=4, max_length=6, pattern=r"^\d+$")
    owner_name: str = Field(..., min_length=1)
    language: Literal["hi", "en", "mr", "ta"] = "hi"
    shop_name: str = Field(..., min_length=1)
    shop_type: Literal["pharmacy", "vet", "kirana", "vendor"] = "pharmacy"
    # 0,0 = location not shared, so no weather advice (never another city's weather)
    lat: float = Field(0, ge=-90, le=90)
    lng: float = Field(0, ge=-180, le=180)
    address: str = ""
    consent_shared_model: bool = True
    consent_analytics: bool = True
    default_return_window_days: int = Field(90, ge=0, le=365)
