from datetime import datetime
from decimal import Decimal
from pydantic import BaseModel, ConfigDict, Field


class RazorpayOrderCreateRequest(BaseModel):
    """Optional override fee amount when initiating a Razorpay TEST MODE order."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"examples": [{"fee_amount": "550.00"}]},
    )

    fee_amount: Decimal | None = Field(default=None, ge=Decimal("1.00"), max_digits=10, decimal_places=2)


class RazorpayOrderResponse(BaseModel):
    """Order metadata passed to client Razorpay TEST Checkout (no secrets)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    clinic_id: int
    appointment_id: int
    provider: str
    provider_order_id: str
    key_id: str
    amount_paise: int
    currency: str
    receipt: str
    status: str
    created_at: datetime


class RazorpayVerifyRequest(BaseModel):
    """Server-side Razorpay signature verification payload."""

    model_config = ConfigDict(extra="forbid")

    razorpay_order_id: str = Field(..., min_length=1, max_length=100)
    razorpay_payment_id: str = Field(..., min_length=1, max_length=100)
    razorpay_signature: str = Field(..., min_length=1, max_length=256)
