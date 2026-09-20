from app.api.parse import router as parse_router
from app.api.jobs import router as job_router

__routers__ = [
    parse_router,
    job_router,
    
]
