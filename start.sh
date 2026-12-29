#!/bin/sh
# Start Manyhands on macOS or Linux: find a Python that is new enough, then open the page.
# Words after the name of this script are handed on, for example:  sh start.sh look
export MANYHANDS_FROM="$PWD"          # file names the person gives are meant from there
cd "$(dirname "$0")" || exit 1

for name in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 /Library/Frameworks/Python.framework/Versions/Current/bin/python3 python; do
  found=$(command -v "$name" 2>/dev/null) || continue
  # On a Mac without Apple's developer tools this one only opens an installer.
  if [ "$found" = /usr/bin/python3 ] && [ "$(uname)" = Darwin ] && ! xcode-select -p >/dev/null 2>&1; then continue; fi
  if "$found" -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then
    exec "$found" -m manyhands "$@"
  fi
done

echo "Manyhands needs Python 3.9 or newer, and this computer has none yet. It is free."
if [ "$(uname)" = Darwin ]; then
  echo "Get it from https://www.python.org/downloads/ and then start this again."
else
  echo "Debian, Ubuntu, Mint, Raspberry Pi:  sudo apt install python3"
  echo "Fedora:                              sudo dnf install python3"
  echo "Arch:                                sudo pacman -S python"
fi
exit 1
