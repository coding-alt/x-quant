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

function readInitial(): ColorMode {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved === "light" || saved === "dark") return saved;
  } catch {
    /* ignore */
  }
  return "dark";
}

export function useThemeMode() {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error("useThemeMode must be used within ThemeProvider");
  return ctx;
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [mode, setModeState] = useState<ColorMode>(readInitial);

  const setMode = (m: ColorMode) => {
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
            token: {
              colorPrimary: "#38bdf8",
              colorInfo: "#38bdf8",
              colorBgBase: "#0a0d14",
              colorBgContainer: "#131a26",
              colorBorder: "#232c3d",
              colorText: "#e8ecf4",
              colorTextSecondary: "#8b95ab",
              borderRadius: 10,
              fontFamily: 'Inter, -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif',
            },
            components: {
              Select: {
                optionSelectedBg: "rgba(56, 189, 248, 0.16)",
                optionActiveBg: "rgba(56, 189, 248, 0.10)",
                selectorBg: "#1a2230",
                multipleItemBg: "transparent",
                multipleItemBorderColor: "transparent",
              },
            },
          }
        : {
            algorithm: antTheme.defaultAlgorithm,
            token: {
              colorPrimary: "#2563eb",
              colorInfo: "#2563eb",
              colorBgBase: "#eef1f6",
              colorBgContainer: "#ffffff",
              colorBorder: "#e1e6ef",
              colorText: "#1b2433",
              colorTextSecondary: "#67708a",
              borderRadius: 10,
              fontFamily: 'Inter, -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif',
            },
            components: {
              Select: {
                optionSelectedBg: "rgba(37, 99, 235, 0.12)",
                optionActiveBg: "rgba(37, 99, 235, 0.08)",
                selectorBg: "#f4f6fb",
                multipleItemBg: "transparent",
                multipleItemBorderColor: "transparent",
              },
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
