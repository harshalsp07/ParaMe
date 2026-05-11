/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
    "./pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./components/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        void: "var(--bg-void)",
        chassis: "var(--bg-chassis)",
        well: "var(--bg-well)",
        raised: "var(--bg-raised)",
        border: {
          DEFAULT: "var(--border-hairline)",
          hairline: "var(--border-hairline)",
          strong: "var(--border-strong)",
        },
        ink: {
          primary: "var(--ink-primary)",
          secondary: "var(--ink-secondary)",
          muted: "var(--ink-muted)",
        },
        signal: {
          DEFAULT: "var(--accent-signal)",
          hover: "var(--accent-signal-hover)",
          wash: "var(--accent-signal-wash)",
          ink: "var(--accent-signal-ink)",
        },
        oxide: "var(--accent-oxide)",
        state: {
          live: "var(--state-live)",
          warn: "var(--state-warn)",
          error: "var(--state-error)",
        },
      },
      borderColor: {
        hairline: "var(--border-hairline)",
        strong: "var(--border-strong)",
      },
      fontFamily: {
        sans: ["var(--font-sans)", "Archivo", "system-ui", "sans-serif"],
        display: ["var(--font-sans)", "Archivo", "system-ui", "sans-serif"],
        mono: ["var(--font-mono)", '"IBM Plex Mono"', "ui-monospace", "SFMono-Regular", "Menlo", "monospace"],
      },
      borderRadius: {
        badge: "6px",
        control: "10px",
        card: "14px",
      },
      maxWidth: {
        "8xl": "90rem",
        "9xl": "100rem",
      },
      transitionTimingFunction: {
        detent: "cubic-bezier(0.2, 0, 0, 1)",
      },
      animation: {
        marquee: "marquee 45s linear infinite",
      },
      keyframes: {
        marquee: {
          "0%": { transform: "translateX(0)" },
          "100%": { transform: "translateX(-50%)" },
        },
      },
    },
  },
  plugins: [],
};
