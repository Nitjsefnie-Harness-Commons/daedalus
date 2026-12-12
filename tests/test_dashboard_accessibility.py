#!/usr/bin/env python3
"""Accessibility checks on the shipped markup, each with a test proving it can
fail."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _dashfield  # noqa: E402
from _jsread import blank_js_comments  # noqa: E402
from _repo import ROOT, iter_tree_files  # noqa: E402


_CONTROL_TAGS = ('input', 'select', 'textarea')


def _js_call_stack(text, pos):
    # Comments are blanked by the caller. Regex literals are not modelled: the
    # balance check turns a misparse into a failure.
    stack = []
    i, end = 0, len(text)
    while i < end:
        char = text[i]
        if char in '\'"`':
            i += 1
            while i < end and text[i] != char:
                i += 2 if text[i] == '\\' else 1
            i += 1
            continue
        if char == '(':
            head = i - 1
            while head >= 0 and text[head].isspace():
                head -= 1
            start = head
            while start >= 0 and (
                    text[start].isalnum() or text[start] in '_$'):
                start -= 1
            name = text[start + 1:head + 1]
            tag = None
            if name == 'h':
                quoted = re.match(r"\s*'([^']*)'", text[i + 1:])
                if quoted:
                    tag = quoted.group(1)
            stack.append((name, tag))
            if i >= pos:
                return stack, None
            i += 1
            continue
        if char == ')':
            if not stack:
                return stack, f'unbalanced ) at offset {i}'
            stack.pop()
            i += 1
            continue
        i += 1
    return stack, None if not stack else 'unclosed call at end of file'


def _attrs_after(text, pos):
    brace = text.find('{', pos)
    if brace < 0:
        return ''
    depth, i, end = 0, brace, len(text)
    while i < end:
        char = text[i]
        if char in '\'"`':
            i += 1
            while i < end and text[i] != char:
                i += 2 if text[i] == '\\' else 1
            i += 1
            continue
        if char == '{':
            depth += 1
        elif char == '}':
            depth -= 1
            if depth == 0:
                return text[brace:i + 1]
        i += 1
    return text[brace:]


def test_every_dashboard_control_carries_an_accessible_name(tmp):
    # Accepted names: `field()` (mints the id and `for`), a wrapping <label>,
    # and `aria-label` for the one control that replaces the cell it edits.
    # Placeholder text is not accepted: Chrome falls back to it, which hid
    # fourteen unnamed controls.
    del tmp
    sources = sorted((ROOT / 'dashboard').rglob('*.js'))
    assert sources, 'no dashboard sources found'
    unnamed, misparsed = [], []
    seen = 0
    for path in sources:
        blanked = blank_js_comments(path.read_text(encoding='utf-8'))
        rel = path.relative_to(ROOT).as_posix()
        for tag in _CONTROL_TAGS:
            for match in re.finditer(r"\bh\(\s*'" + tag + r"'", blanked):
                seen += 1
                line = blanked.count('\n', 0, match.start()) + 1
                stack, problem = _js_call_stack(blanked, match.start())
                if problem:
                    misparsed.append(f'{rel}: {problem}')
                    continue
                enclosing = [name for name, _ in stack[:-1]]
                labelled = [t for name, t in stack[:-1] if t == 'label']
                attrs = _attrs_after(blanked, match.end())
                if 'field' in enclosing or labelled:
                    continue
                if "'aria-label':" in attrs or 'ariaLabel:' in attrs:
                    continue
                unnamed.append(f'{rel}:{line}: <{tag}> has no accessible name')
    assert not misparsed, misparsed
    assert seen >= 30, (
        f'only {seen} controls found — the scan stopped seeing them')
    assert not unnamed, '\n'.join(unnamed)


def test_the_control_name_scan_still_catches_an_unnamed_control(tmp):
    del tmp
    naked = "const x = h('div', {}, h('input', { type: 'text' }));"
    stack, problem = _js_call_stack(naked, naked.index("h('input'"))
    assert problem is None, problem
    assert [name for name, _ in stack[:-1]] == ['h'], stack
    assert [t for _, t in stack[:-1]] == ['div'], stack

    named = ("const x = h('div', {}, field('url', "
             "h('input', { type: 'text' })));")
    stack, problem = _js_call_stack(named, named.index("h('input'"))
    assert problem is None, problem
    assert 'field' in [name for name, _ in stack[:-1]], stack


def test_every_dashboard_image_carries_an_alternative(tmp):
    del tmp
    sources = sorted((ROOT / 'dashboard').rglob('*.js'))
    assert sources, 'no dashboard sources found'
    missing = []
    seen = 0
    for path in sources:
        blanked = blank_js_comments(path.read_text(encoding='utf-8'))
        rel = path.relative_to(ROOT).as_posix()
        for match in re.finditer(r"\bh\(\s*'img'", blanked):
            seen += 1
            line = blanked.count('\n', 0, match.start()) + 1
            attrs = _attrs_after(blanked, match.end())
            if 'alt:' not in attrs:
                missing.append(f'{rel}:{line}: <img> without alt')
    assert seen, 'no dashboard images found — the scan stopped seeing them'
    assert not missing, '\n'.join(missing)


def _css_variables(text):
    block = re.search(r':root\s*\{(.*?)\}', text, re.S)
    assert block, 'no :root block in the stylesheet'
    return dict(re.findall(r'(--[\w-]+)\s*:\s*(#[0-9A-Fa-f]{6})\s*;',
                           block.group(1)))


def _class_colours(text):
    # Only a selector that is exactly one class counts: a descendant or
    # attribute selector gives a colour by context, not one the class carries.
    colours = {}
    for selectors, body in re.findall(r'([^{}]+)\{([^{}]*)\}', text):
        declared = re.search(r'(?<![\w-])color\s*:\s*([^;]+);', body)
        if declared is None:
            continue
        for selector in selectors.split(','):
            name = re.fullmatch(r'\.([\w-]+)', selector.strip())
            if name:
                colours[name.group(1)] = declared.group(1).strip()
    return colours


def _relative_luminance(colour):
    def channel(offset):
        value = int(colour[offset:offset + 2], 16) / 255
        return (value / 12.92 if value <= 0.04045
                else ((value + 0.055) / 1.055) ** 2.4)

    return 0.2126 * channel(1) + 0.7152 * channel(3) + 0.0722 * channel(5)


def _contrast(foreground, background):
    first = _relative_luminance(foreground)
    second = _relative_luminance(background)
    return (max(first, second) + 0.05) / (min(first, second) + 0.05)


_TEXT_VARS = ('--text', '--text-dim', '--text-dimmer',
              '--amber', '--cyan', '--red', '--green', '--violet')


_SURFACE_VARS = ('--bg', '--panel', '--panel-2')


def test_dashboard_text_colours_meet_wcag_contrast(tmp):
    # The labels are 10px, so 4.5:1 is the bar, not 3:1. Every surface is
    # checked because a pairing is one class attribute from changing.
    del tmp
    variables = _css_variables(
        (ROOT / 'dashboard' / 'style.css').read_text(encoding='utf-8'))
    missing = [name for name in _TEXT_VARS + _SURFACE_VARS
               if name not in variables]
    assert not missing, f'stylesheet no longer declares {missing}'
    failures = []
    for text_var in _TEXT_VARS:
        for surface_var in _SURFACE_VARS:
            ratio = _contrast(variables[text_var], variables[surface_var])
            if ratio < 4.5:
                failures.append(
                    f'{text_var} {variables[text_var]} on {surface_var} '
                    f'{variables[surface_var]}: {ratio:.3f}:1')
    assert not failures, '\n'.join(failures)


def test_every_status_line_cell_is_styled_like_the_version_cell(tmp):
    # The contrast test reads custom properties, so it cannot see a cell whose
    # class no rule styles: dropping `sl-meta` from `.sl-v, .sl-meta` leaves
    # four cells uncoloured and it stays green.
    del tmp
    markup = (ROOT / 'dashboard' / 'index.html').read_text(encoding='utf-8')
    footer = re.search(
        r'<footer class="statusline">.*?</footer>', markup, re.S)
    assert footer, 'the status line footer is gone'
    cells = re.findall(
        r'<span class="sl-k">[^<]*</span><span class="([^"]+)"',
        footer.group(0))
    assert len(cells) == 5, cells
    colours = _class_colours(
        (ROOT / 'dashboard' / 'style.css').read_text(encoding='utf-8'))
    version = colours.get('sl-v')
    assert version, 'the version cell has no colour rule of its own'
    for name in cells:
        assert colours.get(name) == version, (
            f'status cell .{name} resolves to {colours.get(name)!r}, '
            f"not the version cell's {version!r}")


def test_the_contrast_check_still_fails_a_failing_pair(tmp):
    del tmp
    assert round(_contrast('#6B7280', '#13151A'), 3) == 3.778
    assert round(_contrast('#474C56', '#13151A'), 3) == 2.119
    assert round(_contrast('#FFFFFF', '#000000'), 1) == 21.0


def test_every_shipped_document_declares_its_language(tmp):
    del tmp
    documents = [ROOT / 'dashboard' / 'index.html',
                 ROOT / 'extension' / 'options.html']
    for path in documents:
        markup = path.read_text(encoding='utf-8')
        rel = path.relative_to(ROOT).as_posix()
        assert re.search(r'<html[^>]*\slang="[a-zA-Z-]+"', markup), (
            f'{rel} declares no document language')
        assert re.search(r'<title>\s*\S', markup), f'{rel} has no title'


def test_every_served_page_declares_its_encoding(tmp):
    # Without a charset the browser falls back to a legacy code page, for
    # classic scripts too: an em dash in a sibling .js renders as three wrong
    # characters.
    del tmp
    pages = [p for p in iter_tree_files(ROOT) if p.suffix == '.html']
    assert pages, 'no HTML pages found to check'
    missing = [
        str(p.relative_to(ROOT)) for p in pages
        if not re.search(r'<meta[^>]*charset', p.read_text(encoding='utf-8'),
                         re.IGNORECASE)]
    assert not missing, f'HTML without a charset declaration: {missing}'


def test_every_static_label_names_a_control(tmp):
    del tmp
    documents = [ROOT / 'dashboard' / 'index.html',
                 ROOT / 'extension' / 'options.html']
    dangling = []
    seen = 0
    for path in documents:
        markup = path.read_text(encoding='utf-8')
        rel = path.relative_to(ROOT).as_posix()
        for match in re.finditer(r'<label\b([^>]*)>', markup):
            seen += 1
            line = markup.count('\n', 0, match.start()) + 1
            target = re.search(r'\sfor="([^"]+)"', match.group(1))
            if not target:
                dangling.append(f'{rel}:{line}: <label> without for=')
                continue
            if f'id="{target.group(1)}"' not in markup:
                dangling.append(
                    f'{rel}:{line}: for="{target.group(1)}" names no element')
    assert seen, 'no labels found in shipped markup'
    assert not dangling, '\n'.join(dangling)


def test_field_associates_every_label_with_its_control(tmp):
    # The source scan cannot prove `field()` writes a `for` that resolves.
    del tmp
    seen = _dashfield.read_field_associations()
    problems = _dashfield.field_association_failures(seen)
    assert not problems, '\n'.join(problems)


def test_the_field_check_rejects_a_label_with_no_associated_control(tmp):
    # Runs the check on the output a `for`-less `field()` would produce.
    del tmp
    named = {'labelTag': 'label', 'labelFor': 'url', 'labelText': 'url',
             'controlId': 'url', 'associated': True}
    chosen = dict(named, labelFor='chosen-id', controlId='chosen-id',
                  labelText='code')
    healthy = dict(named, first=named, second=dict(named, controlId='name'),
                   preset=chosen, styled=named, unique=True,
                   spacerTag='span', spacerHidden='true',
                   spacerClass='label-spacer')
    assert _dashfield.field_association_failures(healthy) == []

    broken = dict(healthy,
                  first=dict(named, labelFor='', controlId='',
                             associated=False))
    problems = _dashfield.field_association_failures(broken)
    assert problems, 'the check accepted a label naming no control'
    assert any('no control is associated' in problem
               for problem in problems), problems

    duplicated = dict(healthy, unique=False)
    problems = _dashfield.field_association_failures(duplicated)
    assert any('same control id' in problem for problem in problems), problems

    unhidden = dict(healthy, spacerHidden=None)
    problems = _dashfield.field_association_failures(unhidden)
    assert any('spacerHidden' in problem for problem in problems), problems
