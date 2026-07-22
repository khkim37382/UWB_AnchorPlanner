/** @type {import('tailwindcss').Config} */
// Tokens mirror the blueprint app (web/) so the two products feel like siblings.
const ch = (v) => `rgb(var(${v}) / <alpha-value>)`;

export default {
  darkMode: "class",
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        bg: ch("--bg"),
        surface: ch("--surface"),
        "surface-2": ch("--surface-2"),
        elevated: ch("--elevated"),
        border: ch("--border"),
        "border-strong": ch("--border-strong"),
        fg: ch("--fg"),
        "fg-muted": ch("--fg-muted"),
        "fg-subtle": ch("--fg-subtle"),
        gold: ch("--gold"),
        "gold-hover": ch("--gold-hover"),
        sky: ch("--sky"),
        success: ch("--success"),
        warning: ch("--warning"),
        danger: ch("--danger"),
      },
      fontFamily: {
        display: ['"Inter Tight"', "Inter", "system-ui", "sans-serif"],
        sans: ["Inter", "system-ui", "sans-serif"],
        mono: ['"JetBrains Mono"', "ui-monospace", "SFMono-Regular", "monospace"],
      },
      borderRadius: { md: "6px", lg: "8px", xl: "12px" },
      boxShadow: {
        card: "0 1px 0 0 rgb(255 255 255 / 0.02) inset, 0 10px 30px -18px rgb(0 0 0 / 0.7)",
        raised: "0 1px 0 0 rgb(255 255 255 / 0.04) inset, 0 18px 40px -20px rgb(0 0 0 / 0.8)",
      },
      letterSpacing: { overline: "0.22em" },
      keyframes: {
        "fade-up": {
          "0%": { opacity: "0", transform: "translateY(8px)" },
          "100%": { opacity: "1", transform: "translateY(0)" },
        },
        indeterminate: {
          "0%": { transform: "translateX(-110%)" },
          "100%": { transform: "translateX(420%)" },
        },
      },
      animation: {
        "fade-up": "fade-up 0.4s cubic-bezier(0.16,1,0.3,1) both",
        indeterminate: "indeterminate 1.2s ease-in-out infinite",
      },
    },
  },
  plugins: [],
};
