#!/usr/bin/env python3
"""
Helpers for mapping MarlinFirmware/Configurations examples to PlatformIO envs.

  marlin_index.py index <marlin_root> <configs_root>        -> JSON index on stdout
  marlin_index.py envs  <marlin_root> <configs_root> <path>  -> envs, one per line
  marlin_index.py envs-dir <marlin_root> <config_dir>        -> envs for the board in <config_dir>/Configuration.h
  marlin_index.py board <config_dir>                         -> the board in <config_dir>/Configuration.h
  marlin_index.py boards <config_dir>                        -> every board it can be built for, and the option that selects each
  marlin_index.py set-board <config_dir> <board>             -> edit <config_dir>/Configuration.h to select <board>; prints the change

The board is the MOTHERBOARD in effect: where a Configuration.h picks one of
several inside #if blocks, the options set in that file decide which.
Such a file can be built for each of those boards, by setting the option the
#if tests: Elegoo/Neptune 2 has `//#define IS_BOARD_1_3` for its second board.

<path> is relative to <configs_root>/config/examples, e.g. "Creality/Ender-3/CrealityV422".
Env discovery follows Marlin's buildroot/bin/mfenvs (pins.h "env:" comments).
"""

import json, re, sys, warnings
from pathlib import Path

MB_RE = re.compile(r'^[ \t]*#define[ \t]+MOTHERBOARD[ \t]+BOARD_(\w+)', re.M)
ENV_RE = re.compile(r'(?:env|lin):(\S+)')
FUNC_NAMES = ('ENABLED', 'DISABLED', 'ALL', 'BOTH', 'ANY', 'EITHER', 'NONE', 'defined')
DIRECTIVE_RE = re.compile(r'^\s*#\s*(\w+)\s*(.*)$')
FUNC_RE = re.compile(r'\b(ENABLED|DISABLED|ALL|BOTH|ANY|EITHER|NONE|defined)\s*(?:\(([^()]*)\)|(\w+))')
EXPR_RE = re.compile(r'(?:\s|\d+|[()<>+-]|[=!<>]=|\b(?:and|or|not)\b)*')

def _number(macros, name, depth=0):
    """The integer a macro (or a literal) stands for; 0 when unknown, as in the preprocessor."""
    if name in ('true', 'false'): return int(name == 'true')
    try:
        return int(name, 0)
    except ValueError:
        pass
    value = macros.get(name)
    return _number(macros, value, depth + 1) if value and depth < 8 else 0

def _enabled(macros, name):
    return name in macros and (macros[name] == '' or _number(macros, name) != 0)

def _condition(macros, expr):
    """Evaluate an #if expression. True, False, or None when it's beyond this parser."""
    def func(m):
        names = [n.strip() for n in (m.group(2) or m.group(3)).split(',') if n.strip()]
        kind = m.group(1)
        if kind == 'defined': return str(int(all(n in macros for n in names)))
        on = [_enabled(macros, n) for n in names]
        return str(int(any(on) if kind in ('ANY', 'EITHER') else not any(on) if kind in ('DISABLED', 'NONE') else all(on)))
    expr = FUNC_RE.sub(func, expr)
    expr = expr.replace('&&', ' and ').replace('||', ' or ')
    expr = re.sub(r'!(?!=)', ' not ', expr)
    expr = re.sub(r'\b(?!(?:and|or|not)\b)[A-Za-z_]\w*', lambda m: str(_number(macros, m.group(0))), expr)
    # Only numbers, comparisons, + - and boolean words get as far as eval
    if len(expr) > 400 or not EXPR_RE.fullmatch(expr): return None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error')    # "1 (2)", from a macro called with arguments
            return bool(eval(expr, {'__builtins__': {}}, {}))
    except Exception:
        return None

def _no_block_comments(text):
    """Blank out /* */ comments, keeping every other character where it was."""
    return re.sub(r'/\*.*?\*/', lambda m: re.sub(r'[^\n]', ' ', m.group(0)), text, flags=re.S)

def active_board(text):
    """
    The MOTHERBOARD that is in effect, following the #if blocks around it
    and the options set earlier in the file. None if no branch defines one.
    """
    text = _no_block_comments(text)
    macros = {}
    stack = []    # One [active, branch_taken, parent_active] for each open #if
    for line in text.splitlines():
        m = DIRECTIVE_RE.match(line.split('//', 1)[0])
        if not m: continue
        word, rest = m.group(1), m.group(2).strip()
        live = all(s[0] for s in stack)
        if word in ('if', 'ifdef', 'ifndef'):
            if word == 'if': on = bool(_condition(macros, rest))
            else: on = (rest.split(' ')[0] in macros) == (word == 'ifdef')
            stack.append([live and on, on, live])
        elif word in ('elif', 'else') and stack:
            s = stack[-1]
            on = not s[1] and (word == 'else' or bool(_condition(macros, rest)))
            s[0] = s[2] and on
            s[1] = s[1] or on
        elif word == 'endif' and stack:
            stack.pop()
        elif live and word == 'define':
            name, _, value = rest.partition(' ')
            if '(' not in name: macros[name] = value.strip()
        elif live and word == 'undef':
            macros.pop(rest, None)
    m = re.fullmatch(r'BOARD_(\w+)', macros.get('MOTHERBOARD', ''))
    return m.group(1) if m else None

def _board_options(text):
    """
    The options the #if blocks around `#define MOTHERBOARD` lines test,
    in file order, each with the numbers it is compared to.
    """
    stack, found = [], {}
    for line in _no_block_comments(text).splitlines():
        m = DIRECTIVE_RE.match(line.split('//', 1)[0])
        if not m: continue
        word, rest = m.group(1), m.group(2).strip()
        if word in ('if', 'ifdef', 'ifndef'): stack.append(rest)
        elif word == 'elif' and stack: stack[-1] += ' ; ' + rest
        elif word == 'endif' and stack: stack.pop()
        elif word == 'define' and rest.split(' ')[0] == 'MOTHERBOARD':
            tests = ' ; '.join(stack)
            for name in re.findall(r'[A-Za-z_]\w*', tests):
                if name in FUNC_NAMES or name == 'MOTHERBOARD': continue
                numbers = found.setdefault(name, [])
                for n in re.findall(r'\b' + name + r'\s*[=!<>]=?\s*(\d+)', tests) + re.findall(r'(\d+)\s*[=!<>]=?\s*' + name + r'\b', tests):
                    if n not in numbers: numbers.append(n)
    return found

def _option_line(text, name):
    """The match for the line that sets an option, commented out or not."""
    return re.search(r'^([ \t]*)(//[ \t]*)?(#define[ \t]+' + re.escape(name) + r'\b)((?:[ \t]+[-\w.]+)?)([^\n]*)$',
                     _no_block_comments(text), re.M)

def set_option(text, name, value):
    """
    Set an option on its own line in a configuration: '' enables it as it is,
    None comments it out, anything else is its new value. None if it has no line.
    """
    m = _option_line(text, name)
    if not m: return None
    indent, off, define, val, tail = m.groups()
    off = off or ''
    if value: val = re.sub(r'\S+$', value, val) if val else ' ' + value
    comment = re.match(r'([ \t]+)(//.*)$', tail)
    if value is None:
        if off: return text
        if comment: tail = comment.group(1)[:max(1, len(comment.group(1)) - 2)] + comment.group(2)   # Keep the comment's column
        line = indent + '//' + define + val + tail
    else:
        if comment: tail = ' ' * len(off) + tail
        line = indent + define + val + tail
    return text[:m.start()] + line + text[m.end():]

def board_choices(text):
    """
    The boards a Configuration.h can be built for. The first is the one in effect,
    with no 'option'. Each of the others has the option that selects it and the
    'value' to give set_option(). A file with one MOTHERBOARD has one choice.
    """
    choices = [{'board': active_board(text), 'option': None, 'value': None}]
    if len(set(MB_RE.findall(_no_block_comments(text)))) < 2: return choices
    for name, numbers in _board_options(text).items():
        m = _option_line(text, name)
        if not m: continue
        for value in ([''] if m.group(2) else [None]) + numbers:
            changed = set_option(text, name, value)
            board = active_board(changed) if changed else None
            if board and all(c['board'] != board for c in choices):
                choices.append({'board': board, 'option': name, 'value': value})
    return choices

def change_text(choice):
    """What selecting a board changes, in Markdown: "`OPTION` enabled". Empty for the board in effect."""
    if not choice['option']: return ''
    how = 'disabled' if choice['value'] is None else f"set to {choice['value']}" if choice['value'] else 'enabled'
    return f"`{choice['option']}` {how}"

def with_board(text, board):
    """The configuration changed to build for `board`, and the choice made. (None, None) if it can't be."""
    for c in board_choices(text):
        if c['board'] == board:
            return (set_option(text, c['option'], c['value']) if c['option'] else text), c
    return None, None

def board_of(config_dir: Path):
    return active_board((config_dir / 'Configuration.h').read_text(errors='replace'))

def envs_for(marlin_root, board, pins_lines=None):
    if pins_lines is None:
        pins_lines = (marlin_root / 'Marlin/src/pins/pins.h').read_text(errors='replace').splitlines()
    mb = re.compile(r'MB\(.*\b' + re.escape(board) + r'\b.*\)')
    envs = []
    for i, line in enumerate(pins_lines):
        if not mb.search(line): continue
        for cand in pins_lines[i:i + 2]:
            if '#include' in cand and '//' in cand:
                for e in ENV_RE.findall(cand.split('//', 1)[1]):
                    if not e.endswith('_xfer') and e not in envs:
                        envs.append(e)
    return envs

def example_dirs(configs_root: Path):
    base = configs_root / 'config/examples'
    for cfg in sorted(base.rglob('Configuration.h')):
        yield cfg.parent.relative_to(base).as_posix(), cfg.parent

def index_item(rel, config_dir: Path, pins_lines):
    """
    One example for the picker: its path, board and envs. An example that can be
    built for several boards also has 'boards', each with its envs and its change.
    """
    choices = board_choices((config_dir / 'Configuration.h').read_text(errors='replace'))
    boards = [{'board': c['board'], 'envs': envs_for(None, c['board'], pins_lines) if c['board'] else [],
               'change': change_text(c).replace('`', '')} for c in choices]
    item = {'path': rel, 'board': boards[0]['board'], 'envs': boards[0]['envs']}
    if len(boards) > 1: item['boards'] = boards
    return item

def build_index(marlin_root: Path, configs_root: Path):
    pins_lines = (marlin_root / 'Marlin/src/pins/pins.h').read_text(errors='replace').splitlines()
    return [index_item(rel, d, pins_lines) for rel, d in example_dirs(configs_root)]

def main(argv):
    if len(argv) >= 3 and argv[0] == 'index':
        print(json.dumps(build_index(Path(argv[1]), Path(argv[2])), separators=(',', ':')))
    elif len(argv) == 4 and argv[0] == 'envs':
        base = (Path(argv[2]) / 'config/examples').resolve()
        d = (base / argv[3]).resolve()
        # Reject anything that escapes config/examples or isn't a real example folder
        if base not in d.parents or not (d / 'Configuration.h').is_file():
            sys.exit(f"Not an example config: {argv[3]}")
        board = board_of(d)
        if not board: sys.exit("No MOTHERBOARD found in Configuration.h")
        print('\n'.join(envs_for(Path(argv[1]), board)))
    elif len(argv) == 3 and argv[0] == 'envs-dir':
        board = board_of(Path(argv[2]))
        if not board: sys.exit("No `#define MOTHERBOARD BOARD_...` was found in your Configuration.h")
        print('\n'.join(envs_for(Path(argv[1]), board)))
    elif len(argv) == 2 and argv[0] == 'board':
        print(board_of(Path(argv[1])) or '')
    elif len(argv) == 2 and argv[0] == 'boards':
        for c in board_choices((Path(argv[1]) / 'Configuration.h').read_text(errors='replace')):
            print(c['board'], change_text(c))
    elif len(argv) == 3 and argv[0] == 'set-board':
        cfg = Path(argv[1]) / 'Configuration.h'
        text = cfg.read_text(errors='replace')
        changed, choice = with_board(text, argv[2])
        if not choice:
            names = ', '.join(f"`{c['board']}`" for c in board_choices(text) if c['board'])
            sys.exit(f"Its boards: {names}." if names else "It has no MOTHERBOARD.")
        if changed != text: cfg.write_text(changed)
        print(change_text(choice))
    else:
        sys.exit(__doc__)

if __name__ == '__main__':
    main(sys.argv[1:])
