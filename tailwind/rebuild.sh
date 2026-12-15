#!/bin/sh
# Rebuilds the inlined Tailwind CSS in index.html after adding or changing utility classes.
set -e
cd "$(dirname "$0")/.."
python3 -c "import re;s=open('index.html').read();open('tailwind/.scan.html','w').write(re.sub(r'/\* TW-BEGIN:.*?/\* TW-END \*/','',s,flags=re.S))"
npx -y tailwindcss@3 -c tailwind/tailwind.config.js -i tailwind/tw.css --minify -o tailwind/out.css
python3 - <<'PY'
import re
s = open('index.html').read()
css = open('tailwind/out.css').read().strip()
new, n = re.subn(r'(/\* TW-BEGIN:[^*]*\*/\n).*?(\n\s*/\* TW-END \*/)', lambda m: m.group(1) + css + m.group(2), s, flags=re.S)
assert n == 1, 'TW markers not found'
open('index.html', 'w').write(new)
print('inlined', len(css), 'bytes of CSS')
PY
rm -f tailwind/.scan.html tailwind/out.css
