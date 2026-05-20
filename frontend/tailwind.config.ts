import type { Config } from "tailwindcss";

export default {
  darkMode: ["class", '[data-theme="dark"]'],
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        bg: "var(--bg)",
        panel: "var(--panel)",
        "panel-strong": "var(--panel-strong)",
        text: "var(--text)",
        muted: "var(--muted)",
        accent: "var(--accent)",
        "accent-strong": "var(--accent-strong)",
        "accent-dark": "var(--accent-dark)",
        line: "var(--line)",
        border: "var(--line)",
        background: "var(--bg)",
        foreground: "var(--text)",
        primary: {
          DEFAULT: "var(--accent)",
          foreground: "var(--bg)"
        },
        secondary: {
          DEFAULT: "var(--panel-strong)",
          foreground: "var(--text)"
        },
        card: {
          DEFAULT: "var(--panel)",
          foreground: "var(--text)"
        },
        input: "var(--line)",
        ring: "var(--accent-strong)"
      },
      boxShadow: {
        ariadne: "var(--shadow)"
      },
      fontFamily: {
        sans: ['"Segoe UI"', '"Helvetica Neue"', "Arial", "sans-serif"],
        mono: ['"Cascadia Code"', "Consolas", "monospace"]
      },
      borderRadius: {
        lg: "8px",
        md: "6px",
        sm: "4px"
      }
    }
  },
  plugins: []
} satisfies Config;
