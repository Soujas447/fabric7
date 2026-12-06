/** @type {import('tailwindcss').Config} */
// Fabric7 visual system: an instrument, not a dashboard.
// Deep-ocean ground, cool ink, and exactly two signal colours: fault (vermilion) and route (chartreuse).
module.exports = {
  content: ["./src/**/*.{ts,tsx}"],
  theme: {
    // Square by default. Only status dots stay round.
    borderRadius: { none: "0", sm: "0", DEFAULT: "0", md: "0", lg: "0", xl: "0", "2xl": "0", full: "9999px" },
    extend: {
      colors: {
        ground: "#0B1D33",
        panel: "#10263F",
        raise: "#173352",
        rule: "rgba(176, 206, 245, 0.13)",
        ink: { DEFAULT: "#EEF4FB", 1: "#EEF4FB", 2: "#A6BCD8", 3: "#7890B0", 4: "#4E6687" },
        muted: "#A6BCD8",
        code: "#CFDDEF",
        fault: "#FF4F2A",
        route: "#D4F25A",
        signal: "#D4F25A",
      },
      fontFamily: {
        mono: ["var(--font-geist-mono)", "ui-monospace", "monospace"],
        sans: ["var(--font-geist-sans)", "ui-sans-serif", "system-ui", "sans-serif"],
      },
      fontSize: {
        hud: ["10.5px", { lineHeight: "15px", letterSpacing: "0.06em" }],
        label: ["10.5px", { lineHeight: "14px", letterSpacing: "0.14em" }],
      },
    },
  },
  plugins: [],
};
