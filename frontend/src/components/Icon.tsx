import type { CSSProperties, ReactNode } from "react";

/**
 * 自绘图标集，参考 Apple SF Symbols：
 * - 24 × 24 网格，内容区 3.5 ~ 20.5
 * - 等宽描边 1.7，圆头圆角
 * - 单色，继承 currentColor
 * - 16 / 18 / 20 / 24 下均保持清晰
 */
export type IconName =
  | "layout"
  | "target"
  | "chart-line"
  | "sliders"
  | "sigma"
  | "database"
  | "cloud"
  | "trend-up"
  | "layers"
  | "sun"
  | "moon"
  | "refresh"
  | "download"
  | "loader"
  | "edit"
  | "trash"
  | "eye"
  | "close"
  | "plus"
  | "play"
  | "check"
  | "alert"
  | "search"
  | "chevron-down"
  | "chevron-left"
  | "chevron-right"
  | "clock"
  | "calendar"
  | "filter"
  | "arrow-up-right";

const PATHS: Record<IconName, ReactNode> = {
  layout: (
    <>
      <rect x="3.5" y="3.5" width="7" height="7" rx="1.8" />
      <rect x="13.5" y="3.5" width="7" height="4.6" rx="1.6" />
      <rect x="13.5" y="11.1" width="7" height="9.4" rx="1.8" />
      <rect x="3.5" y="13.5" width="7" height="7" rx="1.8" />
    </>
  ),
  target: (
    <>
      <circle cx="12" cy="12" r="8" />
      <circle cx="12" cy="12" r="3.1" />
      <path d="M12 2.2v2M12 19.8v2M2.2 12h2M19.8 12h2" />
    </>
  ),
  "chart-line": (
    <>
      <path d="M4 4v16h16" />
      <path d="M7 15.5l3.4-4.2 2.8 2.2L19 7" />
      <circle cx="19" cy="7" r="1.5" fill="currentColor" stroke="none" />
    </>
  ),
  sliders: (
    <>
      <path d="M4 7h2.4M10.4 7H20M4 12h8.4M16.4 12H20M4 17h4.4M12.4 17H20" />
      <circle cx="8.4" cy="7" r="2" fill="currentColor" stroke="none" />
      <circle cx="14.4" cy="12" r="2" fill="currentColor" stroke="none" />
      <circle cx="10.4" cy="17" r="2" fill="currentColor" stroke="none" />
    </>
  ),
  sigma: <path d="M18.5 5H7l5.8 7L7 19h11.5" />,
  database: (
    <>
      <ellipse cx="12" cy="6" rx="8" ry="3" />
      <path d="M4 6v12c0 1.66 3.58 3 8 3s8-1.34 8-3V6" />
      <path d="M4 12c0 1.66 3.58 3 8 3s8-1.34 8-3" />
    </>
  ),
  cloud: (
    <path d="M7.2 18.5h9.6a3.7 3.7 0 0 0 .5-7.37 5.2 5.2 0 0 0-9.96-1.2A3.9 3.9 0 0 0 7.2 18.5z" />
  ),
  "trend-up": (
    <>
      <path d="M4 16.5l5.2-5.2 3 3L20 6.5" />
      <path d="M14.6 6.5H20v5.4" />
    </>
  ),
  layers: (
    <>
      <path d="M12 3.6l8.6 4.3-8.6 4.3-8.6-4.3 8.6-4.3z" />
      <path d="M3.4 12.2l8.6 4.3 8.6-4.3" />
      <path d="M3.4 16.3l8.6 4.3 8.6-4.3" />
    </>
  ),
  sun: (
    <>
      <circle cx="12" cy="12" r="4.1" />
      <path d="M12 2.4v2.1M12 19.5v2.1M2.4 12h2.1M19.5 12h2.1M5.2 5.2l1.5 1.5M17.3 17.3l1.5 1.5M18.8 5.2l-1.5 1.5M6.7 17.3l-1.5 1.5" />
    </>
  ),
  moon: <path d="M20.2 14.6A8.6 8.6 0 0 1 9.4 3.8a8.6 8.6 0 1 0 10.8 10.8z" />,
  refresh: (
    <>
      <path d="M20 11.2A8 8 0 1 0 18.3 17" />
      <path d="M20 4.8v6.4h-6.4" />
    </>
  ),
  download: (
    <>
      <path d="M12 3.8v11" />
      <path d="M7.4 10.4L12 15l4.6-4.6" />
      <path d="M4.8 19.4h14.4" />
    </>
  ),
  loader: (
    <>
      <circle cx="12" cy="12" r="8" opacity="0.22" />
      <path d="M12 4a8 8 0 0 1 8 8" />
    </>
  ),
  edit: (
    <>
      <path d="M4 20l4.4-1L18.6 8.8a2.1 2.1 0 0 0-3-3L5.4 16 4 20z" />
      <path d="M13.4 7.6l3 3" />
    </>
  ),
  trash: (
    <>
      <path d="M4 7h16" />
      <path d="M9 7V5.4A1.4 1.4 0 0 1 10.4 4h3.2A1.4 1.4 0 0 1 15 5.4V7" />
      <path d="M6.5 7l.8 12.1a2 2 0 0 0 2 1.9h5.4a2 2 0 0 0 2-1.9L17.5 7" />
      <path d="M10.2 11v6M13.8 11v6" />
    </>
  ),
  eye: (
    <>
      <path d="M2.6 12S6.1 5.6 12 5.6 21.4 12 21.4 12 17.9 18.4 12 18.4 2.6 12 2.6 12z" />
      <circle cx="12" cy="12" r="2.9" />
    </>
  ),
  close: <path d="M6.2 6.2l11.6 11.6M17.8 6.2L6.2 17.8" />,
  plus: <path d="M12 5.2v13.6M5.2 12h13.6" />,
  play: <path d="M8.2 5.6v12.8L19 12 8.2 5.6z" />,
  check: <path d="M5 12.4l4.6 4.6L19 6.8" />,
  alert: (
    <>
      <path d="M12 4.2l8.8 15.6H3.2L12 4.2z" />
      <path d="M12 10.2v4.2" />
      <circle cx="12" cy="17.2" r="0.9" fill="currentColor" stroke="none" />
    </>
  ),
  search: (
    <>
      <circle cx="11" cy="11" r="6.4" />
      <path d="M15.8 15.8L20 20" />
    </>
  ),
  "chevron-down": <path d="M6.2 9.4L12 15.2l5.8-5.8" />,
  "chevron-left": <path d="M14.6 6.2L8.8 12l5.8 5.8" />,
  "chevron-right": <path d="M9.4 6.2L15.2 12l-5.8 5.8" />,
  clock: (
    <>
      <circle cx="12" cy="12" r="8.4" />
      <path d="M12 7.4V12l3.1 2" />
    </>
  ),
  calendar: (
    <>
      <rect x="4" y="5.6" width="16" height="14.8" rx="2.4" />
      <path d="M8 3.6v4M16 3.6v4M4 10.2h16" />
    </>
  ),
  filter: <path d="M3.8 5.6h16.4l-6.3 7.6v5.6l-3.8-2v-3.6L3.8 5.6z" />,
  "arrow-up-right": <path d="M7 17L17 7M9.2 7H17v7.8" />,
};

export function Icon({
  name,
  size = 18,
  strokeWidth = 1.7,
  className,
  style,
  title,
}: {
  name: IconName;
  size?: number;
  strokeWidth?: number;
  className?: string;
  style?: CSSProperties;
  title?: string;
}) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      style={style}
      role={title ? "img" : undefined}
      aria-label={title}
      aria-hidden={title ? undefined : true}
      focusable="false"
    >
      {PATHS[name]}
    </svg>
  );
}
