from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Point(StrictModel):
    lat: float = Field(ge=-85, le=85)
    lng: float = Field(ge=-180, le=180)


class ActorsRequest(StrictModel):
    riders: int = Field(default=0, ge=0, le=1000)
    restaurants: int = Field(default=0, ge=0, le=100)
    customers: int = Field(default=0, ge=0, le=1000)
    near: Point
    rider_capacity: int = Field(default=2, ge=1, le=10)


class CreateOrder(StrictModel):
    restaurant_id: UUID
    total: int = Field(gt=0, le=100000000, strict=True, description="Integer minor units (paise)")
    delivery_location: Point


class StatusRequest(StrictModel):
    status: Literal["ACCEPTED", "READY", "PICKED_UP", "DELIVERED", "CANCELLED"]


class PaymentData(StrictModel):
    order_id: UUID
    amount: int = Field(gt=0, strict=True)


class PaymentEvent(StrictModel):
    id: str = Field(min_length=1, max_length=200)
    type: Literal["payment.succeeded"]
    data: PaymentData


class SupportRequest(StrictModel):
    order_id: UUID
    question: str = Field(min_length=1, max_length=2000)
