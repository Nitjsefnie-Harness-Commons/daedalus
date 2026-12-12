#!/usr/bin/env python3
"""Verify every version string in the repo agrees, or rewrite them all at once.

The version lives in several places across the extension, the dashboard and the CLI package; SITES below is the list, and the check reports how many it found rather than restating a number that goes stale. Bumping some and not others
leaves no way to tell which code is actually running — the failure the project
rule exists to prevent, and the one that let the dashboard footer sit 13
releases stale.

  python3 scripts/check_versions.py              # check the working tree
  python3 scripts/check_versions.py --staged     # check what a commit would record
  python3 scripts/check_versions.py --rev HEAD   # check a revision
  python3 scripts/check_versions.py --set 0.18.0 # rewrite every site
  python3 scripts/check_versions.py --print      # the canonical version alone

Every site carries the identical string, the manifest included. Chrome accepts
only dot-separated integers there, so the version the tree carries is spelled
that way everywhere rather than translated at one site — a checker that
translates cannot report the disagreement it is translating away.
"""
import argparse
import contextlib
import pathlib
import re
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from version_regions import is_decoy, regions_for  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parent.parent

# Chrome accepts one to four dot-separated integers, each below 65536, and
# every site carries the same string, so the whole tree is limited to that
# shape. [0-9] rather than `\d`, which matches every Unicode decimal digit
# (`\u0661.\u0662.\u0663`) that Chrome does not read as integers. A leading
# zero is a second spelling of an existing value.
_SPELLING = re.compile(r'(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){0,3}')


def spelling_error(version):
    if not _SPELLING.fullmatch(version):
        return (f'{version!r} is not one to four dot-separated integers in '
                f'ASCII digits without a leading zero, so no tree can spell '
                f'it the same way at every site — Chrome refuses it as a '
                f'manifest version')
    if any(int(part) > 65535 for part in version.split('.')):
        return (f'{version!r} has a segment above 65535, which Chrome '
                f'refuses as a manifest version')
    return None


# (path, description, regex). Each regex needs a 'v' group; --set rewrites
# exactly that group.
#
# Every value class is star-quantified: with one-or-more, an empty value
# matched nothing, so a second assignment carrying '' was invisible (#324).
# The anchors keep `*` from matching zero-width on its own.
SITES = [
    ('extension/manifest.json', 'manifest version',
     r'"version"\s*:\s*"(?P<v>[^"]*)"'),
    ('extension/background.js', 'VERSION constant',
     r"const VERSION\s*=\s*'(?P<v>[^']*)'"),
    # A duplicate assignment in another quote style is still valid JavaScript
    # and still wins, so all three string spellings must match (#247). The
    # value excludes only the delimiter `q` captured: excluding all three
    # regressed the single-quote site. The class admits a newline because a
    # backtick value may span lines. Keys may be bare or quoted, with
    # whitespace before either colon; decoys in comments or larger strings are
    # filtered.
    ('extension/page.js', 'GM bridge info.script.version',
     r'''(?P<kq>['"]?)script(?P=kq)\s*:\s*\{\s*'''
     r'''(?P<vq>['"]?)version(?P=vq)\s*:\s*'''
     r'''(?P<q>['"`])(?P<v>(?:(?!(?P=q))[\s\S])*)(?P=q)'''),
    # Both dashboard sites anchor to the element's opening tag, so prose
    # spelling `class="rail-foot">v…` is not a site (#446). Quoted attribute
    # values are admitted whole, so a `>` inside one does not end the tag. The
    # class value admits a token list and whitespace around `=` (#439), and an
    # unquoted single token, so `class=rail-footer` matches nothing.
    #
    # `(?i:...)` covers tag and attribute names only: class values are
    # case-sensitive, so `class='RAIL-FOOT'` is a different element (#522).
    #
    # Both sites admit the whole trailing attribute region, which is sound only
    # while each class names exactly one element in the markup (#522, #538).
    #
    # A malformed tag (an unclosed quote) makes every anchor walk to that
    # quote, which is quadratic, and each lookahead's trailing region is a
    # second unbounded walk: cubic in k for `'<div ' * k + "class='rail-foot' "
    # * k + 'a' * k` (the status twin uses `<span ` and `class='sl-v' `).
    # Where it detonates depends on the interpreter, so no timings are
    # recorded. A capped walk was declined: a cap re-introduces a silent false
    # negative. Each lookahead asserts only what the rest already requires, so
    # it prunes without matching less. No test can catch its removal; do not
    # drop it as dead weight.
    ('dashboard/index.html', 'dashboard rail footer',
     r'''<(?i:div)(?=(?:[^>'"]|'[^']*'|"[^"]*")*>v)'''
     r'''[\t\n\f\r ]+(?:(?:[^>'"]|'[^']*'|"[^"]*")*?'''
     r'''[\t\n\f\r ])?'''
     r'''(?i:class)[\t\n\f\r ]*=[\t\n\f\r ]*'''
     r'''(?:(?P<q>['"])[\t\n\f\r ]*'''
     r'''(?:[^<>'"\t\n\f\r ]+[\t\n\f\r ]+)*rail-foot'''
     r'''(?:[\t\n\f\r ]+[^<>'"\t\n\f\r ]+)*[\t\n\f\r ]*(?P=q)'''
     r'''|rail-foot)'''
     r'''(?:[\t\n\f\r ](?:[^>'"]|'[^']*'|"[^"]*")*)?>v'''
     r'''(?P<v>[^ <]*)'''),
    ('dashboard/index.html', 'dashboard status line',
     r'''<(?i:span)(?=(?:[^>'"]|'[^']*'|"[^"]*")*>[^<]*</(?i:span)>)'''
     r'''[\t\n\f\r ]+(?:(?:[^>'"]|'[^']*'|"[^"]*")*?'''
     r'''[\t\n\f\r ])?'''
     r'''(?i:class)[\t\n\f\r ]*=[\t\n\f\r ]*'''
     r'''(?:(?P<q>['"])[\t\n\f\r ]*'''
     r'''(?:[^<>'"\t\n\f\r ]+[\t\n\f\r ]+)*sl-v'''
     r'''(?:[\t\n\f\r ]+[^<>'"\t\n\f\r ]+)*[\t\n\f\r ]*(?P=q)'''
     r'''|sl-v)'''
     r'''(?:[\t\n\f\r ](?:[^>'"]|'[^']*'|"[^"]*")*)?>'''
     r'''(?P<v>[^<]*)</(?i:span)>'''),
    # pyproject reads this same attribute. Either quote character, because a
    # duplicate `__version__` in the other style is valid Python and wins the
    # binding (#228). The value excludes only the delimiter `q` captured
    # (#319). A backslash-newline continuation is admitted, CR included, so it
    # holds for LF or unnormalized CRLF.
    ('daedalus_cli/__init__.py', 'package __version__',
     r'''__version__\s*=\s*(?P<q>['"])(?P<v>(?:(?!(?P=q))[^\n]'''
     r'''|\\\r?\n)*)(?P=q)'''),
]

CANONICAL = ('extension/background.js', 'VERSION constant')
MANIFEST = ('extension/manifest.json', 'manifest version')


def read_source(path, staged, rev):
    if not staged and rev is None:
        return (REPO / path).read_text(encoding='utf-8')
    spec = f':{path}' if staged else f'{rev}:{path}'
    out = subprocess.run(['git', 'show', spec], cwd=REPO,
                         capture_output=True, text=True)
    if out.returncode != 0:
        raise SystemExit(f'cannot read {spec}: {out.stderr.strip()}')
    return out.stdout


def _find_site(path, desc, pattern, text):
    # Exactly one match is required: re.search would hide a second assignment
    # that the runtime may bind last, and --set would leave it stale.
    regions = regions_for(path, text)
    matches = [m for m in re.finditer(pattern, text)
               if not is_decoy(m, regions)]
    if not matches:
        raise SystemExit(
            f'FAIL: no version found for {desc} in {path} — the file changed '
            f'shape and SITES in {__file__} needs updating')
    if len(matches) > 1:
        # repr'd so an empty value is still visible.
        values = ', '.join(
            repr(v) for v in sorted({m.group('v') for m in matches}))
        raise SystemExit(
            f'FAIL: {desc} in {path} matches {len(matches)} times ({values}) '
            f'— a checker that reports the first match cannot report the '
            f'value the file actually binds')
    return matches[0]


def collect(staged=False, rev=None):
    cache = {}
    found = []
    for path, desc, pattern in SITES:
        if path not in cache:
            cache[path] = read_source(path, staged, rev)
        m = _find_site(path, desc, pattern, cache[path])
        found.append((path, desc, m.group('v')))
    return found


def check(staged=False, rev=None):
    found = collect(staged, rev)
    canonical = next(v for p, d, v in found if (p, d) == CANONICAL)
    problem = spelling_error(canonical)
    if problem:
        print(f'FAIL: {problem}', file=sys.stderr)
        return 1

    bad = [(p, d, v) for p, d, v in found if v != canonical]
    if bad:
        where = 'the index' if staged else (f'rev {rev}' if rev else 'the working tree')
        print(f'FAIL: version strings disagree in {where}. '
              f'{CANONICAL[1]} in {CANONICAL[0]} says {canonical!r}:', file=sys.stderr)
        for p, d, v in bad:
            print(f'  {p}: {d} is {v!r}, expected {canonical!r}',
                  file=sys.stderr)
        print('\nBump every site in one pass: '
              'python3 scripts/check_versions.py --set <version>', file=sys.stderr)
        return 1

    print(f'ok: version {canonical} consistent across '
          f'{len(found)} sites in {len({p for p, _, _ in found})} files')
    return 0


def apply(version):
    # Every file is planned before any is written, so a failure leaves none
    # rewritten (#315).
    problem = spelling_error(version)
    if problem:
        raise SystemExit(f'FAIL: {problem}')

    by_file = {}
    for path, desc, pattern in SITES:
        by_file.setdefault(path, []).append((desc, pattern))

    planned = {}
    for path, entries in by_file.items():
        target = REPO / path
        text = target.read_text(encoding='utf-8')
        for desc, pattern in entries:
            m = _find_site(path, desc, pattern, text)
            start, end = m.span('v')
            text = text[:start] + version + text[end:]
        planned[path] = text

    for path, text in planned.items():
        (REPO / path).write_text(text, encoding='utf-8')
        print(f'set {path} -> {version}')
    return check()


def print_canonical(staged=False, rev=None):
    # The check still runs so a disagreeing tree yields no version; its report
    # goes to stderr, leaving stdout as the version alone.
    with contextlib.redirect_stdout(sys.stderr):
        status = check(staged, rev)
    if status:
        return status
    found = collect(staged, rev)
    print(next(v for p, d, v in found if (p, d) == CANONICAL))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group()
    src.add_argument('--staged', action='store_true',
                     help='read from the index (what a commit would record)')
    src.add_argument('--rev', help='read from a revision, e.g. HEAD')
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument('--set', dest='set_to', metavar='VERSION',
                      help='rewrite every site in the working tree to VERSION')
    mode.add_argument('--print', dest='print_only', action='store_true',
                      help='print the canonical version alone, for a script to read')
    args = ap.parse_args()

    if args.rev is not None and not args.rev:
        raise SystemExit('cannot read an empty revision name: the spec '
                         ':<path> it builds names the index, not a revision')

    if args.set_to is not None:
        if args.staged or args.rev is not None:
            raise SystemExit('--set rewrites the working tree; drop --staged/--rev')
        return apply(args.set_to)
    if args.print_only:
        return print_canonical(staged=args.staged, rev=args.rev)
    return check(staged=args.staged, rev=args.rev)


if __name__ == '__main__':
    raise SystemExit(main())
