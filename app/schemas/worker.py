from uuid import UUID

from pydantic import BaseModel


class ProcessJobItemPayload(BaseModel):
    job_item_id: UUID
