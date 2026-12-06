import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { ConfigProvider, theme as antTheme, App as AntApp } from "antd";

export type ColorMode = "dark" | "light";

type ThemeCtx = {
  mode: ColorMode;
  toggle: () => void;
  setMode: (m: ColorMode) => void;
};

const ThemeContext = createContext<ThemeCtx | null>(null);

const STORAGE_KEY = "xquant-theme";

const FONT =
  '-apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", "Microsoft YaHei", "Helvetica Neue", Arial, sans-serif';

/** 腾讯设计语言：干净、克制、信息密度优先 */
const LIGHT = {
  colorPrimary: "#0052D9",
  colorInfo: "#0052D9",
  colorLink: "#0052D9",
  colorSuccess: "#00A870",
  colorWarning: "#ED7B2F",
  colorError: "#E34D59",
  colorBgBase: "#ffffff",
  colorBgLayout: "#f2f4f7",
  colorBgContainer: "#ffffff",
  colorBgElevated: "#ffffff",
  colorBorder: "#e2e6ee",
  colorBorderSecondary: "#eef1f5",
  colorText: "#1a1f2b",
  colorTextSecondary: "#6b7280",
  colorTextTertiary: "#9aa3b2",
  colorTextQuaternary: "#b6bdc9",
  colorFillSecondary: "#f2f4f7",
  colorFillTertiary: "#f7f8fa",
  borderRadius: 8,
  borderRadiusSM: 6,
  borderRadiusLG: 12,
  controlHeight: 34,
  fontSize: 13,
  fontFamily: FONT,
};

const DARK = {
  colorPrimary: "#4c8dff",
  colorInfo: "#4c8dff",
  colorLink: "#6ba1ff",
  colorSuccess: "#2fbf8f",
  colorWarning: "#f0a43a",
  colorError: "#f26d78",
  colorBgBase: "#0b0f16",
  colorBgLayout: "#0b0f16",
  colorBgContainer: "#121821",
  colorBgElevated: "#151c27",
  colorBorder: "#232c39",
  colorBorderSecondary: "#1c2431",
  colorText: "#e8ecf3",
  colorTextSecondary: "#8b95a7",
  colorTextTertiary: "#5f6b7e",
  colorTextQuaternary: "#495365",
  colorFillSecondary: "#171f2a",
  colorFillTertiary: "#1b2431",
  borderRadius: 8,
  borderRadiusSM: 6,
  borderRadiusLG: 12,
  controlHeight: 34,
  fontSize: 13,
  fontFamily: FONT,
};

function readInitial(): ColorMode {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved === "light" || saved === "dark") return saved;
  } catch {
    /* ignore */
  }
  return "light";
}

export function useThemeMode() {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error("useThemeMode must be used within ThemeProvider");
  return ctx;
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [mode, setModeState] = useState<ColorMode>(readInitial);

  const setMode = (m: ColorMode) => {
    // 先落 DOM 属性，保证同一次 render 内读取 CSS 变量（图表配色）拿到新主题
    document.documentElement.setAttribute("data-theme", m);
    setModeState(m);
    try {
      localStorage.setItem(STORAGE_KEY, m);
    } catch {
      /* ignore */
    }
  };

  const toggle = () => setMode(mode === "dark" ? "light" : "dark");

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", mode);
  }, [mode]);

  const antdTheme = useMemo(
    () =>
      mode === "dark"
        ? {
            algorithm: antTheme.darkAlgorithm,
            token: DARK,
            components: {
              Select: {
                optionSelectedBg: "rgba(76, 141, 255, 0.16)",
                optionActiveBg: "rgba(76, 141, 255, 0.10)",
                selectorBg: "#171f2a",
                multipleItemBg: "transparent",
                multipleItemBorderColor: "transparent",
              },
              DatePicker: {
                cellActiveWithRangeBg: "rgba(76, 141, 255, 0.14)",
              },
              Table: {
                headerBg: "#171f2a",
                rowHoverBg: "#171f2a",
                borderColor: "#232c39",
              },
              Drawer: { colorBgElevated: "#121821" },
              Modal: { contentBg: "#121821", headerBg: "#121821" },
              Tooltip: { colorBgSpotlight: "#1f2733" },
            },
          }
        : {
            algorithm: antTheme.defaultAlgorithm,
            token: LIGHT,
            components: {
              Select: {
                optionSelectedBg: "#e8f0ff",
                optionActiveBg: "#f2f6fd",
                selectorBg: "#ffffff",
                multipleItemBg: "transparent",
                multipleItemBorderColor: "transparent",
              },
              DatePicker: {
                cellActiveWithRangeBg: "#e8f0ff",
              },
              Table: {
                headerBg: "#f7f8fa",
                rowHoverBg: "#f7faff",
                borderColor: "#eef1f5",
              },
              Drawer: { colorBgElevated: "#ffffff" },
              Modal: { contentBg: "#ffffff", headerBg: "#ffffff" },
              Tooltip: { colorBgSpotlight: "#1f2733" },
            },
          },
    [mode],
  );

  const value = useMemo(() => ({ mode, toggle, setMode }), [mode]);

  return (
    <ThemeContext.Provider value={value}>
      <ConfigProvider theme={antdTheme}>
        <AntApp>{children}</AntApp>
      </ConfigProvider>
    </ThemeContext.Provider>
  );
}
