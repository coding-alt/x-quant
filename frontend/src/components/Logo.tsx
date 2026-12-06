type LogoProps = {
  size?: number;
  className?: string;
  /** 用于深色底：图形仍为品牌蓝，描边保持白色 */
  title?: string;
};

/**
 * x-quant 品牌标识：
 * 粗线 = 上升 K 线 / 趋势，细线 = 对照趋势，中心节点 = 因子截面交点。
 * 与 public/favicon.svg 保持完全一致。
 */
export function LogoMark({ size = 38, className, title = "x-quant" }: LogoProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 48 48"
      className={className}
      role="img"
      aria-label={title}
      xmlns="http://www.w3.org/2000/svg"
    >
      <rect width="48" height="48" rx="11.5" fill="#0052D9" />
      <g stroke="#fff" strokeLinecap="round" fill="none">
        <path d="M13.5 34.5L35 13" strokeWidth="6.4" />
        <path d="M15 15L32.5 32.5" strokeWidth="3.4" />
      </g>
    </svg>
  );
}
