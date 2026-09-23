import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

if TYPE_CHECKING:
    from app.db.models.parse_result import ParseResultModel
from app.core.enums import JobItemStatus, Platform
from app.db.base import Base
from app.db.mixins import UUIDMixin


class JobItem(UUIDMixin, Base):
    __tablename__ = "job_items"

    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("jobs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    url: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    platform: Mapped[Platform] = mapped_column(
    Enum(
        Platform,
        values_callable=lambda enum: [item.value for item in enum],
        name="platform",
    ),
    nullable=False,
)

    status: Mapped[JobItemStatus] = mapped_column(
    Enum(
        JobItemStatus,
        values_callable=lambda enum: [item.value for item in enum],
        name="job_item_status",
    ),
    default=JobItemStatus.QUEUED,
    nullable=False,
)

    attempts: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )

    error_type: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    result: Mapped["ParseResultModel | None"] = relationship(
        "ParseResultModel",
        uselist=False,
        cascade="all, delete-orphan",
    )