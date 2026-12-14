import { TooltipIconButton } from "@/components/assistant-ui/elements/tooltip-icon-button";
import { MonitorIcon, MoonIcon, SunIcon } from "lucide-react";
import { useEffect, useState, type FC } from "react";

type Theme = "system" | "light" | "dark";
const KEY = "ai-council:theme";
const ORDER: Theme[] = ["system", "light", "dark"];

function readTheme(): Theme {
  try {
    const saved = localStorage.getItem(KEY);
    if (saved === "light" || saved === "dark" || saved === "system") return saved;
  } catch {
    // storage unavailable
  }
  return "system";
}

function apply(theme: Theme) {
  const dark =
    theme === "dark" || (theme === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
}

export const ThemeToggle: FC = () => {
  const [theme, setTheme] = useState<Theme>(readTheme);

  useEffect(() => {
    apply(theme);
    try {
      localStorage.setItem(KEY, theme);
    } catch {
      // storage unavailable; the choice still applies for this session
    }
    if (theme !== "system") return;
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => apply("system");
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, [theme]);

  const next = ORDER[(ORDER.indexOf(theme) + 1) % ORDER.length];
  const Icon = theme === "light" ? SunIcon : theme === "dark" ? MoonIcon : MonitorIcon;

  return (
    <TooltipIconButton tooltip={`Theme: ${theme} (switch to ${next})`} onClick={() => setTheme(next)}>
      <Icon />
    </TooltipIconButton>
  );
};
