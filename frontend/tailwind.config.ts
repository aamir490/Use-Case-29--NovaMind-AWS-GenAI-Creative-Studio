import type { Config } from "tailwindcss";

export default {
  darkMode: ["class", '[data-theme="dark"]'],
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: { extend: { colors: { ink: "var(--ink)", paper: "var(--paper)", accent: "var(--accent)" } } },
  plugins: [],
} satisfies Config;
