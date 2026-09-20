from datetime import datetime

from sqlalchemy import DateTime, Enum, Integer, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.enums import JobStatus
from app.db.base import Base
from app.db.mixins import UUIDMixin


class Job(UUIDMixin, Base):
    __tablename__ = "jobs"

    status: Mapped[JobStatus] = mapped_column(
    Enum(
        JobStatus,
        values_callable=lambda enum: [item.value for item in enum],
        name="job_status",
    ),
    default=JobStatus.QUEUED,
    nullable=False,
)

    total_items: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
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