/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        page: "#141415",
        sidebar: "#0f0f10",
        card: "#19191b",
        raised: "#232325",
        ink: "#ededed",
        secondary: "#a1a1a6",
        muted: "#85858b",
        accent: "#3b82f6",
        signal: "#38bdf8",
        lamp: {
          green: "#4cc38a",
          amber: "#e5a93c",
          red: "#e5484d",
        },
      },
      fontFamily: {
        sans: ["IBM Plex Sans", "Geist", "ui-sans-serif", "system-ui", "sans-serif"],
        mono: ["IBM Plex Mono", "ui-monospace", "monospace"],
      },
      borderRadius: {
        ctrl: "8px",
        card: "12px",
        panel: "16px",
      },
    },
  },
  plugins: [],
};
