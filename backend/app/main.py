from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from .api import data, factors, strategies
from .config import settings
from .db import Base, SessionLocal, engine, ensure_schema
from .logging_setup import setup_logging
from .services import backtest_engine, data_hub, factor_service

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    setup_logging()
    Base.metadata.create_all(bind=engine)
    ensure_schema()
    data_hub.reconcile_orphan_jobs()
    db = SessionLocal()
    try:
        factor_service.seed_qlib_factors(db)
        factor_service.seed_tdx_factors(db)
        backtest_engine.ensure_default_strategy(db)
    except Exception:
        logger.exception("startup seed failed")
        db.rollback()
    finally:
        db.close()
    logger.info("app ready on %s:%s", settings.host, settings.port)
    yield


app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
# 因子目录 / K 线等 JSON 体积较大，压缩后前端首屏明显更快
app.add_middleware(GZipMiddleware, minimum_size=2048)
app.include_router(data.router)
app.include_router(factors.router)
app.include_router(strategies.router)


@app.get("/api/health")
def health():
    from .services.tdx_client import tdx_client

    return {"status": "ok", "app": settings.app_name, "tdx": tdx_client.status()}
