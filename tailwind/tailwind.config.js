// Build the inlined stylesheet for ../index.html (see CLAUDE.md "Styling"):
//   sh tailwind/rebuild.sh
module.exports = {
  content: ['./tailwind/.scan.html'], // index.html minus the inlined CSS (written by rebuild.sh)
  darkMode: 'class',
  corePlugins: { preflight: true },
  theme: {
    extend: {
      fontFamily: {
        sans: ['system-ui', '-apple-system', '"Segoe UI"', 'Roboto', '"Helvetica Neue"', 'Arial', 'sans-serif'],
        mono: ['ui-monospace', 'SFMono-Regular', 'Menlo', 'Consolas', '"Liberation Mono"', 'monospace'],
      },
      colors: {
        lab: { 950: '#070a10', 900: '#0d131f', 850: '#131b2b', 800: '#1c273d', 700: '#2b3b5a' },
      },
    },
  },
};
