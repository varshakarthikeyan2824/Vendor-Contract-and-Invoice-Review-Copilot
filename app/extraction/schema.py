"""The structured shape of an extracted invoice, validated by Pydantic."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator

Department = Literal["IT", "Facilities", "Operations"]


def _clean_number(v):
    """Accept '225,993.60', '₹1,200', or '' from the model; leave real numbers alone."""
    if isinstance(v, str):
        v = v.replace(",", "").replace("₹", "").replace("INR", "").strip()
        return None if v == "" else v
    return v


def _clean_text(v):
    if isinstance(v, str):
        v = v.strip()
        return v or None
    return v


class LineItem(BaseModel):
    description: str
    quantity: float
    unit: str | None = None
    unit_rate: float
    amount: float

    @field_validator("quantity", "unit_rate", "amount", mode="before")
    @classmethod
    def _numbers(cls, v):
        return _clean_number(v)

    @field_validator("unit", mode="before")
    @classmethod
    def _unit(cls, v):
        return _clean_text(v)


class InvoiceExtraction(BaseModel):
    vendor: str | None = None
    invoice_number: str | None = None
    invoice_date: date | None = None
    department: Department | None = None
    lines: list[LineItem] = Field(default_factory=list)
    subtotal: float | None = None
    tax: float | None = None
    total: float | None = None
    legibility: Literal["high", "medium", "low"] = "high"

    @field_validator("vendor", "invoice_number", "invoice_date", "department", mode="before")
    @classmethod
    def _blank_to_none(cls, v):
        return _clean_text(v)

    @field_validator("subtotal", "tax", "total", mode="before")
    @classmethod
    def _numbers(cls, v):
        return _clean_number(v)
