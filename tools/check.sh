#!/bin/sh
# Run every test, eight independent parts at a time, on each Python given (default: python3).
#   tools/check.sh                      all parts on python3
#   tools/check.sh /usr/bin/python3 python3
# A test class with the word "slow" on its first line is split up into its single tests.
cd "$(dirname "$0")/.." || exit 1
[ $# -gt 0 ] || set -- python3
out=$(mktemp -d) || exit 1
trap 'rm -rf "$out"' EXIT
start=$(date +%s)
for python in "$@"; do
  "$python" -c "
import re, pathlib, sys
parts = []
for f in sorted(pathlib.Path('tests').glob('test_*.py')):
    text = f.read_text(encoding='utf-8')
    for name, rest, body in re.findall(r'^class (\w+)\((?:unittest\.TestCase|\w*Case)\):(.*)\n((?:(?!class ).*\n)*)', text, re.M):
        slow = 'slow' in rest
        parts += [(not slow, f'tests.{f.stem}.{name}.{test}') for test in re.findall(r'^    def (test_\w+)', body, re.M)] if slow else [(True, f'tests.{f.stem}.{name}')]
for _, part in sorted(parts, key=lambda p: p[0]):
    print(sys.argv[1], part)
" "$python" >> "$out/parts"
done
export out
sort -s -k2.1,2.1 "$out/parts" | xargs -P 8 -n 2 sh -c '
  tag=$(echo "$0" | tr "/" "_").$1
  "$0" -W error::ResourceWarning -m unittest "$1" > "$out/$tag" 2>&1
  echo $? > "$out/$tag.code"'
bad=0 tests=0
while read -r python part; do
  file=$out/$(echo "$python" | tr '/' '_').$part
  if [ "$(cat "$file.code" 2>/dev/null)" != 0 ] || grep -q ResourceWarning "$file"; then
    bad=1
    echo "=== FAILED: $python $part"
    tail -60 "$file"
  else
    tests=$((tests + $(sed -n 's/^Ran \([0-9]*\) test.*/\1/p' "$file")))
  fi
done < "$out/parts"
echo "$tests tests passed in $(wc -l < "$out/parts" | tr -d ' ') parts, $(($(date +%s) - start)) seconds"
exit $bad
