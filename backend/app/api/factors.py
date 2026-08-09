from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_db
from ..services import factor_service
from ..services.data_hub import load_panel
from ..services.expr_engine import eval_on_panel

router = APIRouter(prefix="/api/factors", tags=["factors"])


class FactorCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    expression: str = Field(min_length=1)
    description: str = ""


class FactorUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    expression: str | None = Field(default=None, min_length=1)
    description: str | None = None


class FactorPreview(BaseModel):
    expression: str
    symbols: list[str] | None = None


@router.post("/seed")
def seed_factors(force: bool = False, db: Session = Depends(get_db)):
    return factor_service.seed_qlib_factors(db, force=force)


@router.post("/seed-tdx")
def seed_tdx_factors(force: bool = False, db: Session = Depends(get_db)):
    return factor_service.seed_tdx_factors(db, force=force)


@router.get("")
def list_factors(
    source: str | None = None,
    q: str | None = None,
    limit: int = Query(200, le=2000),
    offset: int = 0,
    db: Session = Depends(get_db),
):
    rows = factor_service.list_factors(db, source=source, q=q, limit=limit, offset=offset)
    return [
        {
            "id": r.id,
            "name": r.name,
            "expression": r.expression,
            "category": r.category,
            "source": r.source,
            "description": r.description,
        }
        for r in rows
    ]


@router.post("")
def create_factor(body: FactorCreate, db: Session = Depends(get_db)):
    try:
        row = factor_service.create_custom_factor(db, body.name, body.expression, body.description)
    except Exception as e:
        raise HTTPException(400, str(e)) from e
    return {"id": row.id, "name": row.name, "expression": row.expression, "source": row.source}


@router.delete("/{factor_id}")
def delete_factor(factor_id: int, db: Session = Depends(get_db)):
    try:
        return factor_service.delete_custom_factor(db, factor_id)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e


@router.put("/{factor_id}")
def update_factor(factor_id: int, body: FactorUpdate, db: Session = Depends(get_db)):
    try:
        row = factor_service.update_custom_factor(
            db,
            factor_id,
            name=body.name,
            expression=body.expression,
            description=body.description,
        )
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {
        "id": row.id,
        "name": row.name,
        "expression": row.expression,
        "category": row.category,
        "source": row.source,
        "description": row.description,
    }


@router.post("/preview")
def preview_factor(body: FactorPreview, db: Session = Depends(get_db)):
    """因子预览：强制抽样 + 近窗，禁止全市场全历史拖垮进程。"""
    import pandas as pd
    from sqlalchemy import select, text

    from ..config import settings
    from ..models import Instrument

    max_n = max(1, int(settings.factor_preview_max_symbols))
    lookback = max(30, int(settings.factor_preview_lookback_days))
    symbols = list(body.symbols or [])
    if not symbols:
        rows = (
            db.execute(
                select(Instrument.symbol)
                .where(
                    (Instrument.kind == "stock")
                    | (Instrument.kind.is_(None))
                    | (Instrument.kind == "")
                )
                .order_by(Instrument.symbol)
                .limit(max_n)
            )
            .scalars()
            .all()
        )
        symbols = list(rows)
    else:
        symbols = symbols[:max_n]

    end = db.execute(text("SELECT max(trade_date) FROM daily_bars")).scalar()
    if not end:
        raise HTTPException(400, "无行情数据，请先同步")
    end_s = str(end)[:10]
    start_s = (pd.Timestamp(end_s) - pd.Timedelta(days=lookback)).strftime("%Y-%m-%d")

    panel = load_panel(db, symbols, start=start_s, end=end_s, lookback_calendar_days=0)
    if panel.empty:
        raise HTTPException(400, "无行情数据，请先同步")
    try:
        out = eval_on_panel(body.expression, panel)
    except Exception as e:
        raise HTTPException(400, f"表达式错误: {e}") from e
    latest = out.dropna().sort_values("trade_date").groupby("symbol", observed=True).tail(1)
    return {
        "rows": [
            {
                "symbol": r.symbol,
                "trade_date": str(pd_date(r.trade_date)),
                "value": None if r.value != r.value else float(r.value),
            }
            for r in latest.itertuples(index=False)
        ],
        "meta": {"symbols": len(symbols), "start": start_s, "end": end_s},
    }


def pd_date(v):
    import pandas as pd

    return pd.Timestamp(v).date()
