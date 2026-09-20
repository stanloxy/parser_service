from fastapi import APIRouter

from app.schemas.parser import ParseRequest, ParseResult
from app.services.parse import ParseService


router = APIRouter()

parse_service = ParseService()


@router.post("/parse", response_model=ParseResult)
def parse_video(request: ParseRequest):
    return parse_service.parse(
        url=request.url,
        platform=request.platform,
    )
