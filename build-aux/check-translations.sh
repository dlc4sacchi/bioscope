#!/bin/sh
# Every shipped locale must cover the current source strings.
set -eu
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# Recent gettext versions query Git for timestamps, including untracked files.
set --
if xgettext --help | grep -q -- --no-git; then set -- --no-git; fi

# Extract independently of POTFILES.in so a new source file cannot silently
# disappear from every catalog. Blueprint uses C-style calls to gettext.
find bioscope -type f -name '*.py' -print > "$work/sources"
grep '^data/' po/POTFILES.in >> "$work/sources"
xgettext "$@" --from-code=UTF-8 --keyword=_ --files-from="$work/sources" -o "$work/current.pot"
find bioscope/resources -type f -name '*.blp' -print > "$work/blueprints"
xgettext "$@" --from-code=UTF-8 --keyword=_ --language=C --join-existing \
    --files-from="$work/blueprints" -o "$work/current.pot"

# A translation with no matching LINGUAS entry is never installed.
sed 's/#.*//' po/LINGUAS | awk '{for (i=1; i<=NF; i++) print "po/" $i ".po"}' | LC_ALL=C sort > "$work/installed"
printf '%s\n' po/*.po | LC_ALL=C sort > "$work/catalogs"
diff -u "$work/installed" "$work/catalogs"

for catalog in po/*.po; do
    lang=$(basename "$catalog" .po)
    msgfmt --check -o "$work/$lang.mo" "$catalog"
    msgcmp --no-fuzzy-matching "$catalog" "$work/current.pot"
done

# Desktop search splits keywords only at ASCII semicolons. Read the compiled
# translations so obsolete entries, quoting and English fallback work as in GTK.
python3 - "$work" <<'PYTHON'
import gettext
import sys
from pathlib import Path

(desktop,) = Path("data").glob("*.desktop.in")
keywords = next(
    line.removeprefix("Keywords=")
    for line in desktop.read_text(encoding="utf-8").splitlines()
    if line.startswith("Keywords=")
)
for file in Path(sys.argv[1]).glob("*.mo"):
    with file.open("rb") as stream:
        words = gettext.GNUTranslations(stream).gettext(keywords)
    if not words.endswith(";") or any(c in words for c in ",.،؛၊，"):
        sys.exit(f"po/{file.stem}.po has invalid desktop keyword separators: {words}")
PYTHON
