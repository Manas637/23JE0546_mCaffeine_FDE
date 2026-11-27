import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def _uuid_str() -> str:
    return str(uuid.uuid4())


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(128), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    roles: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    created_pos: Mapped[list["PurchaseOrder"]] = relationship(
        back_populates="creator", foreign_keys="PurchaseOrder.created_by"
    )


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    # Unique constraint enforced directly in the database (allows multiple NULLs for incomplete manual drafts)
    po_number: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True, index=True)
    po_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    vendor_name: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Money stored strictly as integer paise (1 INR = 100 paise), never floats
    document_total_paise: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    calculated_total_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    totals_match: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    extraction_method: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    extraction_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Status: DRAFT | SUBMITTED | APPROVED | REJECTED
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT", index=True)
    created_by: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )

    pdf_storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    pdf_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    pdf_size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    creator: Mapped["User"] = relationship(
        back_populates="created_pos", foreign_keys=[created_by]
    )
    line_items: Mapped[list["POLineItem"]] = relationship(
        back_populates="purchase_order",
        cascade="all, delete-orphan",
        order_by="POLineItem.line_order",
    )
    action_history: Mapped[list["POActionHistory"]] = relationship(
        back_populates="purchase_order",
        cascade="all, delete-orphan",
        order_by="POActionHistory.created_at",
    )

    __table_args__ = (
        Index(
            "uq_purchase_orders_po_number_norm",
            text("lower(trim(po_number))"),
            unique=True,
            sqlite_where=text("po_number IS NOT NULL"),
            postgresql_where=text("po_number IS NOT NULL"),
        ),
    )


class POLineItem(Base):
    __tablename__ = "po_line_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    po_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    line_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sku: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3), nullable=False, default=Decimal("0"))
    unit_price_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    line_total_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)

    purchase_order: Mapped["PurchaseOrder"] = relationship(back_populates="line_items")


class POActionHistory(Base):
    """Append-only audit log for PO actions. Never edited or deleted via API/UI."""

    __tablename__ = "po_action_history"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    po_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    actor_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    actor_username: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    to_status: Mapped[str] = mapped_column(String(20), nullable=False)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    purchase_order: Mapped["PurchaseOrder"] = relationship(back_populates="action_history")
