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
    panel = load_panel(db, body.symbols)
    if panel.empty:
        raise HTTPException(400, "无行情数据，请先同步")
    try:
        out = eval_on_panel(body.expression, panel)
    except Exception as e:
        raise HTTPException(400, f"表达式错误: {e}") from e
    latest = out.dropna().sort_values("trade_date").groupby("symbol").tail(1)
    return {
        "rows": [
            {
                "symbol": r.symbol,
                "trade_date": str(pd_date(r.trade_date)),
                "value": None if r.value != r.value else float(r.value),
            }
            for r in latest.itertuples(index=False)
        ]
    }


def pd_date(v):
    import pandas as pd

    return pd.Timestamp(v).date()
