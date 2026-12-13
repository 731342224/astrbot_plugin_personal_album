/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  darkMode: ['class', '[data-theme="dark"]'],
  theme: {
    extend: {
      fontFamily: {
        sans: [
          '-apple-system',
          'BlinkMacSystemFont',
          '"SF Pro Text"',
          '"Inter"',
          '"PingFang SC"',
          '"Microsoft YaHei"',
          'sans-serif',
        ],
        mono: [
          '"JetBrains Mono"',
          '"SF Mono"',
          'ui-monospace',
          'SFMono-Regular',
          'Menlo',
          'monospace',
        ],
      },
      colors: {
        album: {
          bg: 'var(--album-bg)',
          surface: 'var(--album-surface)',
          elevated: 'var(--album-elevated)',
          border: 'var(--album-border)',
          text: 'var(--album-text)',
          muted: 'var(--album-text-muted)',
          accent: 'var(--album-accent)',
          onAccent: 'var(--album-on-accent)',
        },
      },
    },
  },
  plugins: [],
}
