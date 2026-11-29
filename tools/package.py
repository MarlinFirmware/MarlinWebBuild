#!/usr/bin/env python3
"""
Details of how a build is packaged and described.

  package.py folder <board> <env>
      Print the SD card folder the firmware must be in, or nothing for the card's root.

  package.py readme-paths <config>
      Print where a README for <config> could be, relative to the Configurations repo,
      nearest first (for a sparse checkout).

  package.py readme <configs_root> <config> <configs_repo> <configs_sha> <out_dir>
      Copy the example's nearest README to <out_dir>/README.md and write
      <out_dir>/README_REPLY.md, a version that's safe to post in an issue comment.
      Prints that README's path, or nothing if the example has none.
"""

import posixpath, re, sys
from pathlib import Path
from urllib.parse import quote, unquote

# Creality STM32F4 bootloaders only look for firmware in this folder. Marlin marks only
# env:STM32F401RE_creality (-DSTM32F4_UPDATE_FOLDER), and env:STM32F401RC_creality is
# shared with boards like the Sermoon V1, so go by the board.
FOLDER_BOARDS = {'CREALITY_V24S1_301F4': 'STM32F4_UPDATE',   # Ender-3 S1 (F4), S1 Pro, S1 Plus
                 'CREALITY_F401RE':      'STM32F4_UPDATE'}   # Ender-5 S1

MAX_REPLY = 50000       # Characters. A GitHub comment holds 65536, including the rest of the reply.

def folder(board, env):
    if env.endswith('_nobootloader'): return ''     # Flashed with a programmer, not from the SD card
    return FOLDER_BOARDS.get(board, '')

def readme_paths(config):
    """READMEs that apply to <config>: its own folder, then each parent below config/examples."""
    parts = config.split('/')
    return ['/'.join(['config/examples', *parts[:n], 'README.md']) for n in range(len(parts), 0, -1)]

# Code is left alone: nothing in it is linked or notifies anyone
CODE_RE = re.compile(r'(^[ \t]*(?P<fence>`{3,}|~{3,}).*?(?:^[ \t]*(?P=fence)[`~]*[ \t]*$|\Z)'
                     r'|(?<!`)(?P<tick>`+)(?!`)(?:(?!\n[ \t]*\n).)+?(?<!`)(?P=tick)(?!`))', re.M | re.S)
# [text](target "title"), [id]: target, and <a href=""> / <img src="">
INLINE_RE = re.compile(r'(\]\(\s*)(<[^<>\n]*>|(?:[^()\s]|\([^()\s]*\))+)')
REFDEF_RE = re.compile(r'(^ {0,3}\[[^\]^\n]+\]:[ \t]+)(<[^<>\n]*>|\S+)', re.M)
HTML_RE = re.compile(r'(<(a|img)\b[^<>]*?\s(?:href|src)\s*=\s*)(["\'])(.*?)\3', re.I | re.S)
ISSUE_URL_RE = re.compile(r'https?://(?:www\.)?github\.com/(?=[\w.-]+/[\w.-]+/(?:issues|pull|discussions)/\d)')
URL_RE = re.compile(r'''(https?://[^\s<>()"'\]]+)''')

def absolute(target, base_dir, repo, sha, image):
    """A README's relative link as a full URL at the same Configurations commit."""
    if re.match(r'[a-z][a-z0-9+.-]*:|//', target, re.I): return target
    path, mark, anchor = target.partition('#')
    if path:
        path = unquote(path.partition('?')[0])
        path = posixpath.normpath(path.lstrip('/') if path.startswith('/') else posixpath.join(base_dir, path))
        if path == '..' or path.startswith('../'): return target
    else:
        path = posixpath.join(base_dir, 'README.md')
    kind = 'raw' if image else 'blob'       # GitHub redirects blob/ to tree/ for folders
    return f'https://github.com/{repo}/{kind}/{sha}/{quote(path)}{mark}{anchor}'

def for_comment(text, readme, repo, sha):
    """<readme> text with full links, and nothing that notifies people or marks other issues."""
    base_dir = posixpath.dirname(readme)

    def link(target, image):
        bare = target[1:-1] if target.startswith('<') else target
        return absolute(bare, base_dir, repo, sha, image)

    def inline(m):
        # An image's "!" is before the matching "[", which may hold nested brackets
        s, i, depth = m.string, m.start(), 0
        while i >= 0:
            depth += {']': 1, '[': -1}.get(s[i], 0)
            if not depth: break
            i -= 1
        return m[1] + link(m[2], i > 0 and s[i - 1] == '!')

    def prose(part):
        part = INLINE_RE.sub(inline, part)
        part = REFDEF_RE.sub(lambda m: m[1] + link(m[2], bool(re.search(r'\.(png|jpe?g|gif|svg|webp)>?$', m[2], re.I))), part)
        part = HTML_RE.sub(lambda m: m[1] + m[3] + link(m[4], m[2].lower() == 'img') + m[3], part)
        # Links to issues and PRs would add "mentioned this" entries to them
        part = ISSUE_URL_RE.sub('https://redirect.github.com/', part)
        pieces = URL_RE.split(part)         # Odd pieces are URLs, which stay as they are
        for i in range(0, len(pieces), 2):
            pieces[i] = re.sub(r'(?<![\w`])@(?=[A-Za-z0-9])', '@<!---->', pieces[i])          # @user
            pieces[i] = re.sub(r'(?<!&)(#|\bGH-)(?=\d+\b)', r'\1<!---->', pieces[i])          # #123
        return ''.join(pieces)

    # Swap code out for placeholders so the rest can be handled as one piece
    code = []
    def hold(m):
        code.append(m[0])
        return f'\0{len(code) - 1}\0'
    out = prose(CODE_RE.sub(hold, text.replace('\0', '')))
    return re.sub('\0(\\d+)\0', lambda m: code[int(m[1])], out)

def write_readme(root, config, repo, sha, out):
    for rel in readme_paths(config):
        src = root / rel
        if src.is_file() and not src.is_symlink(): break
    else:
        return ''
    text = src.read_text(encoding='utf-8-sig', errors='replace').replace('\r\n', '\n')
    reply = for_comment(text, rel, repo, sha).strip()
    if len(reply) > MAX_REPLY:
        url = f'https://github.com/{repo}/blob/{sha}/{quote(rel)}'
        reply = f'This README is too long to include here. [Read it on GitHub]({url}).'
    out.mkdir(parents=True, exist_ok=True)
    (out / 'README.md').write_text(text, encoding='utf-8')
    (out / 'README_REPLY.md').write_text(reply + '\n', encoding='utf-8')
    return rel

def main(argv):
    if len(argv) == 3 and argv[0] == 'folder':
        print(folder(argv[1], argv[2]))
    elif len(argv) == 2 and argv[0] == 'readme-paths':
        print('\n'.join(readme_paths(argv[1])))
    elif len(argv) == 6 and argv[0] == 'readme':
        print(write_readme(Path(argv[1]), argv[2], argv[3], argv[4], Path(argv[5])))
    else:
        sys.exit(__doc__)

if __name__ == '__main__':
    main(sys.argv[1:])
