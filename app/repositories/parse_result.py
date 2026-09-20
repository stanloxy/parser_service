from app.db.models.parse_result import ParseResultModel
from app.repositories.sqlalchemy import SQLAlchemyRepository


class ParseResultRepository(SQLAlchemyRepository[ParseResultModel]):
    model = ParseResultModel