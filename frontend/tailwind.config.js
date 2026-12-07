/** @type {import('tailwindcss').Config} */
// BidTrust design tokens (Minimal Soft Neo-Brutalism). See DESIGN_SYSTEM.md.
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        canvas: '#F6F7F2', // application background
        surface: '#FFFFFF', // primary surface
        subtle: '#F0F2EC', // secondary surface
        ink: '#192820', // primary text
        muted: '#727A73', // secondary text
        line: '#26372D', // strong borders
        hairline: '#DADED6', // dividers inside panels
        accent: { DEFAULT: '#C8F2B5', strong: '#A9E58F' }, // primary brand accent
        mint: '#E5F4DE', // muted green (eligible, success)
        butter: { DEFAULT: '#F5F2C5', ink: '#6B5D12' }, // pending decisions and warnings
        lilac: { DEFAULT: '#EAE4F4', ink: '#4E3F73' }, // AI-specific elements
        danger: { DEFAULT: '#A73737', surface: '#F9E2DF' }, // genuine errors and violations
        // Legacy aliases still referenced by unreachable legacy modules.
        primary: '#26372D',
        secondary: { light: '#E5F4DE', DEFAULT: '#192820', dark: '#192820' },
        background: { light: '#F6F7F2', DEFAULT: '#F0F2EC', dark: '#DADED6' },
      },
      fontFamily: {
        sans: ['Manrope', 'ui-sans-serif', 'system-ui', 'Segoe UI', 'sans-serif'],
      },
      borderRadius: {
        btn: '10px',
        card: '16px',
      },
      fontSize: {
        display: ['32px', { lineHeight: '40px', letterSpacing: '-0.02em', fontWeight: '750' }],
      },
      boxShadow: {
        soft: '0 1px 2px rgba(25, 40, 32, 0.06)',
        pop: '0 12px 32px -12px rgba(25, 40, 32, 0.28)',
      },
    },
  },
  plugins: [],
};
