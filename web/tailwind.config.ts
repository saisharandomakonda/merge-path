import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        cream: "#080B10",
        ink: "#E7EDF4",
        edge: "#2A3441",
        forest: "#5EE28B",
        oxblood: "#FB7185",
        navy: "#76A9FA",
        surface: "#10151D",
        raised: "#151C26",
        amber: "#FBBF24",
        gray: {
          500: "#8F9AA9",
          600: "#AAB4C2",
        },
      },
      fontFamily: {
        serif: ["'Source Serif Pro'", "Lora", "Georgia", "serif"],
        sans: ["Inter", "'IBM Plex Sans'", "system-ui", "sans-serif"],
        mono: ["'JetBrains Mono'", "Menlo", "monospace"],
      },
      borderRadius: { sm: "2px", DEFAULT: "3px", md: "4px" },
    },
  },
  plugins: [],
};

export default config;
