import { useEffect, useMemo, useRef, useState, type MouseEvent } from "react";

export type QuotePoint = {
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
};

type ChartColors = {
  up: string;
  down: string;
  grid: string;
  axis: string;
  tipBg: string;
  tipBorder: string;
  tipText: string;
};

function fmtVol(v: number): string {
  if (v >= 1e8) return `${(v / 1e8).toFixed(1)}亿`;
  if (v >= 1e4) return `${(v / 1e4).toFixed(0)}万`;
  return String(Math.round(v));
}

function fmtPrice(v: number): string {
  return v.toFixed(2);
}

/** 个股/指数日 K：价格蜡烛 + 成交量 */
export function QuoteKlineChart({ data, colors }: { data: QuotePoint[]; colors: ChartColors }) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [hover, setHover] = useState<number | null>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width ?? 0;
      setWidth(w);
    });
    ro.observe(el);
    setWidth(el.clientWidth);
    return () => ro.disconnect();
  }, []);

  const layout = useMemo(() => {
    const w = Math.max(width, 1);
    const height = 360;
    const pad = { l: 52, r: 36, t: 10, b: 24 };
    const gap = 10;
    const volH = 78;
    const priceH = height - pad.t - pad.b - volH - gap;
    const innerW = Math.max(1, w - pad.l - pad.r);
    const n = data.length;
    const slot = n > 0 ? innerW / n : innerW;
    const bodyW = Math.max(1, Math.min(slot * 0.72, 14));

    let lo = Infinity;
    let hi = -Infinity;
    let maxVol = 0;
    for (const d of data) {
      if (d.low < lo) lo = d.low;
      if (d.high > hi) hi = d.high;
      if (d.volume > maxVol) maxVol = d.volume;
    }
    if (!Number.isFinite(lo) || !Number.isFinite(hi) || hi <= lo) {
      lo = 0;
      hi = 1;
    }
    const padY = (hi - lo) * 0.04 || hi * 0.01 || 0.01;
    lo -= padY;
    hi += padY;
    if (maxVol <= 0) maxVol = 1;

    const xAt = (i: number) => pad.l + (i + 0.5) * slot;
    const yPrice = (p: number) => pad.t + ((hi - p) / (hi - lo)) * priceH;
    const yVol = (v: number) => pad.t + priceH + gap + volH - (v / maxVol) * volH;
    const volBase = pad.t + priceH + gap + volH;

    const yTicks = 4;
    const priceTicks: { y: number; label: string }[] = [];
    for (let i = 0; i <= yTicks; i++) {
      const p = hi - ((hi - lo) * i) / yTicks;
      priceTicks.push({ y: yPrice(p), label: fmtPrice(p) });
    }

    const xLabelIdx: number[] = [];
    if (n > 0) {
      const target = Math.min(6, n);
      for (let i = 0; i < target; i++) {
        xLabelIdx.push(Math.round((i * (n - 1)) / Math.max(1, target - 1)));
      }
    }

    return {
      w,
      height,
      pad,
      gap,
      volH,
      priceH,
      slot,
      bodyW,
      lo,
      hi,
      maxVol,
      xAt,
      yPrice,
      yVol,
      volBase,
      priceTicks,
      xLabelIdx,
      priceBottom: pad.t + priceH,
      volTop: pad.t + priceH + gap,
    };
  }, [width, data]);

  const tip = hover != null && data[hover] ? data[hover] : null;

  const onMove = (ev: MouseEvent<SVGSVGElement>) => {
    if (!data.length) return;
    const rect = ev.currentTarget.getBoundingClientRect();
    const x = ev.clientX - rect.left;
    const i = Math.min(data.length - 1, Math.max(0, Math.floor((x - layout.pad.l) / layout.slot)));
    if (x < layout.pad.l || x > layout.w - layout.pad.r) {
      setHover(null);
      return;
    }
    setHover(i);
  };

  return (
    <div className="quote-kline" ref={ref}>
      {tip ? (
        <div
          className="quote-kline-tip"
          style={{ background: colors.tipBg, borderColor: colors.tipBorder, color: colors.tipText }}
        >
          <span className="mono">{tip.date}</span>
          <span>
            开 <b>{fmtPrice(tip.open)}</b>
          </span>
          <span>
            高 <b>{fmtPrice(tip.high)}</b>
          </span>
          <span>
            低 <b>{fmtPrice(tip.low)}</b>
          </span>
          <span className={tip.close >= tip.open ? "up" : "dn"}>
            收 <b>{fmtPrice(tip.close)}</b>
          </span>
          <span>
            量 <b>{fmtVol(tip.volume)}</b>
          </span>
        </div>
      ) : null}
      {width > 0 && data.length > 0 ? (
        <svg
          width={layout.w}
          height={layout.height}
          onMouseMove={onMove}
          onMouseLeave={() => setHover(null)}
          role="img"
          aria-label="日K线"
        >
          {layout.priceTicks.map((t) => (
            <g key={t.label}>
              <line
                x1={layout.pad.l}
                x2={layout.w - layout.pad.r}
                y1={t.y}
                y2={t.y}
                stroke={colors.grid}
                strokeDasharray="3 3"
              />
              <text x={layout.pad.l - 6} y={t.y + 3} textAnchor="end" fill={colors.axis} fontSize={11}>
                {t.label}
              </text>
            </g>
          ))}

          <line
            x1={layout.pad.l}
            x2={layout.w - layout.pad.r}
            y1={layout.priceBottom}
            y2={layout.priceBottom}
            stroke={colors.grid}
          />

          {data.map((d, i) => {
            const cx = layout.xAt(i);
            const up = d.close >= d.open;
            const color = up ? colors.up : colors.down;
            const yH = layout.yPrice(d.high);
            const yL = layout.yPrice(d.low);
            const yO = layout.yPrice(d.open);
            const yC = layout.yPrice(d.close);
            const bodyTop = Math.min(yO, yC);
            const bodyH = Math.max(1, Math.abs(yC - yO));
            const volY = layout.yVol(d.volume);
            return (
              <g key={d.date}>
                <line x1={cx} x2={cx} y1={yH} y2={yL} stroke={color} strokeWidth={1} />
                <rect
                  x={cx - layout.bodyW / 2}
                  y={bodyTop}
                  width={layout.bodyW}
                  height={bodyH}
                  fill={color}
                  stroke={color}
                />
                <rect
                  x={cx - layout.bodyW / 2}
                  y={volY}
                  width={layout.bodyW}
                  height={Math.max(1, layout.volBase - volY)}
                  fill={color}
                  opacity={0.45}
                />
              </g>
            );
          })}

          {layout.xLabelIdx.map((i, li) => {
            const d = data[i];
            if (!d) return null;
            const isFirst = li === 0;
            const isLast = li === layout.xLabelIdx.length - 1;
            const anchor = isFirst ? "start" : isLast ? "end" : "middle";
            // 首尾略向内收，避免贴边裁切
            let x = layout.xAt(i);
            if (isFirst) x = Math.max(x, layout.pad.l);
            if (isLast) x = Math.min(x, layout.w - 4);
            return (
              <text
                key={`x-${d.date}-${i}`}
                x={x}
                y={layout.height - 6}
                textAnchor={anchor}
                fill={colors.axis}
                fontSize={11}
              >
                {d.date.slice(0, 7)}
              </text>
            );
          })}

          {hover != null && data[hover] ? (
            <line
              x1={layout.xAt(hover)}
              x2={layout.xAt(hover)}
              y1={layout.pad.t}
              y2={layout.volBase}
              stroke={colors.axis}
              strokeDasharray="4 3"
              opacity={0.55}
            />
          ) : null}

          <text x={layout.pad.l} y={layout.volTop + 12} fill={colors.axis} fontSize={10}>
            成交量
          </text>
        </svg>
      ) : null}
    </div>
  );
}
