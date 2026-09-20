from fastapi import FastAPI

from app.api.exceptions import __exception_handlers__
from app.api.routers import __routers__


app = FastAPI(
    title="Parser Service",
    version="0.1.0",
)

for exception_class, handler in __exception_handlers__:
    app.add_exception_handler(exception_class, handler)

for router in __routers__:
    app.include_router(router, prefix="/v1")


@app.get("/health")
async def health():
    return {"status": "ok"}
