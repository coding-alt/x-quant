"""因子注册：内置完整 Alpha158/Alpha360（与 qlib 源码一致），并支持自定义。"""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..models import FactorDef


def _alpha158_features() -> list[tuple[str, str]]:
    try:
        from qlib.contrib.data.loader import Alpha158DL

        fields, names = Alpha158DL.get_feature_config()
        return list(zip(names, fields))
    except Exception:
        return _build_alpha158()


def _alpha360_features() -> list[tuple[str, str]]:
    try:
        from qlib.contrib.data.loader import Alpha360DL

        fields, names = Alpha360DL.get_feature_config()
        return list(zip(names, fields))
    except Exception:
        return _build_alpha360()


def _build_alpha360() -> list[tuple[str, str]]:
    fields: list[str] = []
    names: list[str] = []
    for prefix, tmpl0, tmpl in [
        ("CLOSE", "$close/$close", "Ref($close, %d)/$close"),
        ("OPEN", "$open/$close", "Ref($open, %d)/$close"),
        ("HIGH", "$high/$close", "Ref($high, %d)/$close"),
        ("LOW", "$low/$close", "Ref($low, %d)/$close"),
        ("VWAP", "$vwap/$close", "Ref($vwap, %d)/$close"),
        ("VOLUME", "$volume/($volume+1e-12)", "Ref($volume, %d)/($volume+1e-12)"),
    ]:
        for i in range(59, 0, -1):
            fields.append(tmpl % i)
            names.append(f"{prefix}{i}")
        fields.append(tmpl0)
        names.append(f"{prefix}0")
    return list(zip(names, fields))


def _build_alpha158() -> list[tuple[str, str]]:
    """对齐 qlib Alpha158DL 默认 config。"""
    fields: list[str] = []
    names: list[str] = []

    fields += [
        "($close-$open)/$open",
        "($high-$low)/$open",
        "($close-$open)/($high-$low+1e-12)",
        "($high-Greater($open, $close))/$open",
        "($high-Greater($open, $close))/($high-$low+1e-12)",
        "(Less($open, $close)-$low)/$open",
        "(Less($open, $close)-$low)/($high-$low+1e-12)",
        "(2*$close-$high-$low)/$open",
        "(2*$close-$high-$low)/($high-$low+1e-12)",
    ]
    names += ["KMID", "KLEN", "KMID2", "KUP", "KUP2", "KLOW", "KLOW2", "KSFT", "KSFT2"]

    for field in ("open", "high", "low", "vwap"):
        fields.append(f"${field}/$close")
        names.append(field.upper() + "0")

    windows = [5, 10, 20, 30, 60]
    fields += [f"Ref($close, {d})/$close" for d in windows]
    names += [f"ROC{d}" for d in windows]
    fields += [f"Mean($close, {d})/$close" for d in windows]
    names += [f"MA{d}" for d in windows]
    fields += [f"Std($close, {d})/$close" for d in windows]
    names += [f"STD{d}" for d in windows]
    fields += [f"Slope($close, {d})/$close" for d in windows]
    names += [f"BETA{d}" for d in windows]
    fields += [f"Rsquare($close, {d})" for d in windows]
    names += [f"RSQR{d}" for d in windows]
    fields += [f"Resi($close, {d})/$close" for d in windows]
    names += [f"RESI{d}" for d in windows]
    fields += [f"Max($high, {d})/$close" for d in windows]
    names += [f"MAX{d}" for d in windows]
    fields += [f"Min($low, {d})/$close" for d in windows]
    names += [f"MIN{d}" for d in windows]
    fields += [f"Quantile($close, {d}, 0.8)/$close" for d in windows]
    names += [f"QTLU{d}" for d in windows]
    fields += [f"Quantile($close, {d}, 0.2)/$close" for d in windows]
    names += [f"QTLD{d}" for d in windows]
    fields += [f"Rank($close, {d})" for d in windows]
    names += [f"RANK{d}" for d in windows]
    fields += [f"($close-Min($low, {d}))/(Max($high, {d})-Min($low, {d})+1e-12)" for d in windows]
    names += [f"RSV{d}" for d in windows]
    fields += [f"IdxMax($high, {d})/{d}" for d in windows]
    names += [f"IMAX{d}" for d in windows]
    fields += [f"IdxMin($low, {d})/{d}" for d in windows]
    names += [f"IMIN{d}" for d in windows]
    fields += [f"(IdxMax($high, {d})-IdxMin($low, {d}))/{d}" for d in windows]
    names += [f"IMXD{d}" for d in windows]
    fields += [f"Corr($close, Log($volume+1), {d})" for d in windows]
    names += [f"CORR{d}" for d in windows]
    fields += [f"Corr($close/Ref($close,1), Log($volume/Ref($volume, 1)+1), {d})" for d in windows]
    names += [f"CORD{d}" for d in windows]
    fields += [f"Mean($close>Ref($close, 1), {d})" for d in windows]
    names += [f"CNTP{d}" for d in windows]
    fields += [f"Mean($close<Ref($close, 1), {d})" for d in windows]
    names += [f"CNTN{d}" for d in windows]
    fields += [f"Mean($close>Ref($close, 1), {d})-Mean($close<Ref($close, 1), {d})" for d in windows]
    names += [f"CNTD{d}" for d in windows]
    fields += [
        f"Sum(Greater($close-Ref($close, 1), 0), {d})/(Sum(Abs($close-Ref($close, 1)), {d})+1e-12)"
        for d in windows
    ]
    names += [f"SUMP{d}" for d in windows]
    fields += [
        f"Sum(Greater(Ref($close, 1)-$close, 0), {d})/(Sum(Abs($close-Ref($close, 1)), {d})+1e-12)"
        for d in windows
    ]
    names += [f"SUMN{d}" for d in windows]
    fields += [
        f"(Sum(Greater($close-Ref($close, 1), 0), {d})-Sum(Greater(Ref($close, 1)-$close, 0), {d}))"
        f"/(Sum(Abs($close-Ref($close, 1)), {d})+1e-12)"
        for d in windows
    ]
    names += [f"SUMD{d}" for d in windows]
    fields += [f"Mean($volume, {d})/($volume+1e-12)" for d in windows]
    names += [f"VMA{d}" for d in windows]
    fields += [f"Std($volume, {d})/($volume+1e-12)" for d in windows]
    names += [f"VSTD{d}" for d in windows]
    fields += [
        f"Std(Abs($close/Ref($close, 1)-1)*$volume, {d})/(Mean(Abs($close/Ref($close, 1)-1)*$volume, {d})+1e-12)"
        for d in windows
    ]
    names += [f"WVMA{d}" for d in windows]
    fields += [
        f"Sum(Greater($volume-Ref($volume, 1), 0), {d})/(Sum(Abs($volume-Ref($volume, 1)), {d})+1e-12)"
        for d in windows
    ]
    names += [f"VSUMP{d}" for d in windows]
    fields += [
        f"Sum(Greater(Ref($volume, 1)-$volume, 0), {d})/(Sum(Abs($volume-Ref($volume, 1)), {d})+1e-12)"
        for d in windows
    ]
    names += [f"VSUMN{d}" for d in windows]
    fields += [
        f"(Sum(Greater($volume-Ref($volume, 1), 0), {d})-Sum(Greater(Ref($volume, 1)-$volume, 0), {d}))"
        f"/(Sum(Abs($volume-Ref($volume, 1)), {d})+1e-12)"
        for d in windows
    ]
    names += [f"VSUMD{d}" for d in windows]

    return list(zip(names, fields))


def _unique_factor_name(source: str, name: str) -> str:
    # Alpha158 / Alpha360 存在同名（如 OPEN0），入库时加前缀避免冲突
    if source == "qlib_alpha360":
        return name if name.startswith("A360_") else f"A360_{name}"
    return name


def seed_qlib_factors(db: Session, force: bool = False) -> dict:
    existing = {f.name: f for f in db.execute(select(FactorDef)).scalars().all()}
    added = 0

    packs = [
        ("qlib_alpha158", _alpha158_features()),
        ("qlib_alpha360", _alpha360_features()),
    ]
    for source, pairs in packs:
        for raw_name, expression in pairs:
            name = _unique_factor_name(source, raw_name)
            if name in existing and not force:
                continue
            if name in existing and force:
                row = existing[name]
                row.expression = expression
                row.source = source
                row.category = "qlib"
            else:
                db.add(
                    FactorDef(
                        name=name,
                        expression=expression,
                        category="qlib",
                        source=source,
                        description=f"Imported from {source}",
                    )
                )
                existing[name] = None  # type: ignore[assignment]
                added += 1
    db.commit()
    total = list(db.execute(select(FactorDef)).scalars().all())
    return {
        "added": added,
        "total": len(total),
        "alpha158": sum(1 for f in total if f.source == "qlib_alpha158"),
        "alpha360": sum(1 for f in total if f.source == "qlib_alpha360"),
        "custom": sum(1 for f in total if f.source == "custom"),
    }


def create_custom_factor(db: Session, name: str, expression: str, description: str = "") -> FactorDef:
    row = FactorDef(
        name=name,
        expression=expression,
        category="custom",
        source="custom",
        description=description,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def delete_custom_factor(db: Session, factor_id: int) -> dict:
    row = db.get(FactorDef, factor_id)
    if row is None:
        raise KeyError(f"因子不存在: {factor_id}")
    if row.source != "custom":
        raise PermissionError("仅允许删除自定义因子，内置 qlib 因子不可删")
    name = row.name
    db.delete(row)
    db.commit()
    return {"ok": True, "id": factor_id, "name": name}


def update_custom_factor(
    db: Session,
    factor_id: int,
    *,
    name: str | None = None,
    expression: str | None = None,
    description: str | None = None,
) -> FactorDef:
    import json

    from ..models import StrategyDef

    row = db.get(FactorDef, factor_id)
    if row is None:
        raise KeyError(f"因子不存在: {factor_id}")
    if row.source != "custom":
        raise PermissionError("仅允许修改自定义因子，内置 qlib 因子不可改")

    old_name = row.name
    new_name = (name if name is not None else old_name).strip()
    if not new_name:
        raise ValueError("名称不能为空")
    if expression is not None:
        expr = expression.strip()
        if not expr:
            raise ValueError("表达式不能为空")
        row.expression = expr
    if description is not None:
        row.description = description

    if new_name != old_name:
        clash = db.execute(select(FactorDef).where(FactorDef.name == new_name)).scalar_one_or_none()
        if clash is not None:
            raise ValueError(f"因子名称已存在: {new_name}")
        row.name = new_name
        # 同步策略配置中引用的旧名
        for s in db.execute(select(StrategyDef)).scalars().all():
            cfg = json.loads(s.config_json or "{}")
            factors = cfg.get("factors") or []
            if old_name in factors:
                cfg["factors"] = [new_name if x == old_name else x for x in factors]
                s.config_json = json.dumps(cfg, ensure_ascii=False)

    db.commit()
    db.refresh(row)
    return row


def seed_tdx_factors(db: Session, force: bool = False) -> dict:
    """导入通达信公式衍生的自定义因子。"""
    from .tdx_factors import TDX_CUSTOM_FACTORS

    existing = {f.name: f for f in db.execute(select(FactorDef)).scalars().all()}
    added = 0
    updated = 0
    for item in TDX_CUSTOM_FACTORS:
        name = item["name"]
        if name in existing:
            if force:
                row = existing[name]
                row.expression = item["expression"]
                row.description = item["description"]
                row.category = "tdx"
                row.source = "custom"
                updated += 1
            continue
        db.add(
            FactorDef(
                name=name,
                expression=item["expression"],
                category="tdx",
                source="custom",
                description=item["description"],
            )
        )
        added += 1
    db.commit()
    total_custom = db.execute(select(func.count()).select_from(FactorDef).where(FactorDef.source == "custom")).scalar() or 0
    return {"added": added, "updated": updated, "custom_total": int(total_custom), "pack": len(TDX_CUSTOM_FACTORS)}


def list_factors(
    db: Session,
    source: str | None = None,
    q: str | None = None,
    limit: int = 500,
    offset: int = 0,
) -> list[FactorDef]:
    stmt = select(FactorDef)
    if source:
        stmt = stmt.where(FactorDef.source == source)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(FactorDef.name.like(like), FactorDef.expression.like(like)))
    stmt = stmt.order_by(FactorDef.source, FactorDef.name).offset(offset).limit(limit)
    return list(db.execute(stmt).scalars().all())
