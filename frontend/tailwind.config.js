/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        ink: "#172438",
        muted: "#66758a",
        line: "#e5eaf1",
        canvas: "#f6f7fb",
        brand: "#3158d4",
        "brand-dark": "#2547b7",
        teal: "#168a83",
        amber: "#b7791f",
        rose: "#b64255",
      },
      boxShadow: {
        card: "0 6px 26px rgba(27, 45, 80, 0.06)",
      },
      fontFamily: {
        sans: ["Inter", "ui-sans-serif", "system-ui", "Segoe UI", "sans-serif"],
      },
    },
  },
  plugins: [],
};
