#!/usr/bin/env python3
"""
Fetch, unpack and check the configuration a user attached to a build request.

  user_config.py fetch <url>... <out_dir>    download the zips from issue attachments, unpack, check
  user_config.py check <dir>                 check files already on disk

Writes the accepted files to <out_dir> and prints a JSON summary. Exits non-zero
with a message suitable for posting back to the user if anything is wrong.

The files may come in up to MAX_ZIPS zips (some users zip each file on its own),
as long as no file is in more than one of them.

An uploaded configuration is compiled on our runner, and a compiler can be made to
read files from the build machine (#include, #embed, asm(".incbin ...")) and put
them in the firmware we publish. So only these preprocessor directives are allowed:
define, undef, if, ifdef, ifndef, elif, else, endif, error, warning, plus the exact
lines stock files use: "#pragma once" and "#include <avr/pgmspace.h>". Outside of
comments and strings, token pasting (##), asm and _Pragma are not allowed either.

Each Configuration.h on the import-2.1.x branch of MarlinFirmware/Configurations
(the repo's default branch, so a common download) has two #error lines that stop
the build. They're removed, and the summary has "import": true so the user can be told.

SHOW_CUSTOM_BOOTSCREEN and CUSTOM_STATUS_SCREEN_IMAGE make Marlin include _Bootscreen.h
and _Statusscreen.h. A configuration that enables one without its file can't compile,
so it's refused here, before anything is built. The exception is a configuration that
names the example it came from (CONFIG_EXAMPLES_DIR): a missing file is then taken from
that example, at the Configurations ref in the CONFIGS_REF environment variable, and the
summary lists it in "defaults", and its option in "options", so the user can be told.
"""

import io, json, os, re, sys, urllib.error, urllib.parse, urllib.request, zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import net

ALLOWED_FILES = ('Configuration.h', 'Configuration_adv.h', '_Bootscreen.h', '_Statusscreen.h')
REQUIRED_FILE = 'Configuration.h'
MAX_ZIPS = 4               # Zips in one request
MAX_ZIP = 4 << 20          # Each downloaded zip
MAX_FILE = 2 << 20         # Each unpacked file (bitmaps can be large)
MAX_TOTAL = 6 << 20        # All unpacked files, from all zips

# The file name can be any characters GitHub leaves in it or escapes (%2B for +, %E4%B8%AD for a
# non-English letter), except those that end a link or start another part of a URL.
URL_RE = re.compile(r'https://github\.com/user-attachments/files/\d+/'
                    r'(?:%(?!2[Ff]|5[Cc])[0-9A-Fa-f]{2}|[^\s/\\?#%<>"\'`\[\]])+\.zip')

DIRECTIVES = {'define', 'undef', 'if', 'ifdef', 'ifndef', 'elif', 'else', 'endif', 'error', 'warning'}
EXACT_LINES = {'#pragma once', '#include <avr/pgmspace.h>'}
BANNED = [(re.compile(r'##|%:%:'), 'token pasting (##)'),
          (re.compile(r'\b(?:__)?asm(?:__)?\b'), 'inline assembly (asm)'),
          (re.compile(r'\b_Pragma\b'), '_Pragma'),
          (re.compile(r'\?\?[=/\'()!<>-]'), 'a trigraph'),
          (re.compile(r'\bincbin\b', re.I), '.incbin')]

# Options whose bitmap file Marlin includes from beside the configuration files
SCREEN_FILES = (('SHOW_CUSTOM_BOOTSCREEN', '_Bootscreen.h'), ('CUSTOM_STATUS_SCREEN_IMAGE', '_Statusscreen.h'))

# The example a configuration came from, as its stock files state it
EXAMPLES_DIR_RE = re.compile(r'^[ \t]*#[ \t]*define[ \t]+CONFIG_EXAMPLES_DIR[ \t]+"([^"\n]+)"', re.M)
EXAMPLE_URL = 'https://raw.githubusercontent.com/MarlinFirmware/Configurations/{ref}/config/examples/{path}'

IMPORT_ERROR_RE = re.compile(r"""\s*#\s*error\s+"(?:Don't build with import-|Use the 'bugfix\.\.\.' or 'release\.\.\.' configurations)""")

class Rejected(Exception): pass

def find_urls(text):
    return list(dict.fromkeys(URL_RE.findall(text or '')))

def download(url):
    if not URL_RE.fullmatch(url): raise Rejected('The attachment link must be a GitHub file attachment ending in `.zip`.')
    url = ''.join(c if c.isascii() else urllib.parse.quote(c) for c in url)
    req = urllib.request.Request(url, headers={'User-Agent': 'MarlinWebBuild'})
    def read():
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read(MAX_ZIP + 1)
    data = net.retry(read)
    if len(data) > MAX_ZIP: raise Rejected(f'The zip is larger than {MAX_ZIP >> 20} MB. Include only the configuration files.')
    return data

def base_name(info):
    return info.filename.replace('\\', '/').rsplit('/', 1)[-1]

def unpack(data, total=0):
    """{name: text} for the allowed files in the zip. Folders inside the zip are ignored.
    total is the size already unpacked from other zips."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise Rejected("The attachment isn't a valid zip file.")
    files, ignored, renamed = {}, [], []
    infos = [i for i in z.infolist() if not i.is_dir()]
    present = {base_name(i) for i in infos}
    for info in infos:
        name = base_name(info)
        if info.filename.startswith('__MACOSX/') or name.startswith('._') or name == '.DS_Store': continue
        if (info.external_attr >> 16) & 0o170000 == 0o120000:
            raise Rejected(f'`{name}` in the zip is a symbolic link. Zip the files themselves.')
        # A file saved as "Configuration.h.txt" is used as "Configuration.h", unless the zip has that too
        if name.lower().endswith('.txt') and name[:-4] in ALLOWED_FILES and name[:-4] not in present:
            renamed.append(name); name = name[:-4]
        if name not in ALLOWED_FILES:
            ignored.append(info.filename); continue
        if name in files: raise Rejected(f'The zip has more than one `{name}`. Include one set of configuration files.')
        if info.file_size > MAX_FILE: raise Rejected(f'`{name}` is larger than {MAX_FILE >> 20} MB.')
        total += info.file_size
        if total > MAX_TOTAL: raise Rejected('The attached files are too large together.')
        with z.open(info) as fh: raw = fh.read(MAX_FILE + 1)
        if len(raw) > MAX_FILE: raise Rejected(f'`{name}` is larger than {MAX_FILE >> 20} MB.')
        if raw.startswith(b'\xef\xbb\xbf'): raw = raw[3:]
        try: text = raw.decode('utf-8')
        except UnicodeDecodeError: text = raw.decode('latin-1')
        files[name] = text
    return files, ignored, renamed, total

def unpack_all(zips):
    """The files of all the zips together. A file may be in only one of them."""
    files, ignored, renamed, total = {}, [], [], 0
    for data in zips:
        f, i, r, total = unpack(data, total)
        for name in f:
            if name in files: raise Rejected(f'`{name}` is in more than one of the zips. Attach each file only once.')
        files.update(f); ignored += i; renamed += r
    if REQUIRED_FILE not in files:
        where = 'the zip' if len(zips) == 1 else 'any of the zips'
        raise Rejected(f'No `{REQUIRED_FILE}` was found in {where}. Zip your `Configuration.h` and `Configuration_adv.h`.')
    return files, ignored, renamed

def strip_code(text):
    """Text with comments and string/char literals blanked, line structure kept."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if text.startswith('//', i):
            j = text.find('\n', i); j = n if j < 0 else j
            i = j
        elif text.startswith('/*', i):
            j = text.find('*/', i + 2); j = n if j < 0 else j + 2
            out.append('\n' * text.count('\n', i, j) or ' '); i = j
        elif c in '"\'':
            j = i + 1
            while j < n and text[j] != c and text[j] != '\n':
                j += 2 if text[j] == '\\' else 1
            out.append(c + c); i = j + 1
        else:
            out.append(c); i += 1
    return ''.join(out)

def check_text(name, text):
    code = strip_code(re.sub(r'\\\r?\n', '', text).replace('\r\n', '\n'))   # Splice continued lines like cpp does
    for lineno, line in enumerate(code.split('\n'), 1):
        s = line.strip()
        m = re.match(r'(?:#|%:)\s*(\w*)', s)
        if m:
            d = m.group(1)
            if d not in DIRECTIVES and ' '.join(s.replace('%:', '#', 1).split()) not in EXACT_LINES:
                raise Rejected(f'`{name}` line {lineno}: `#{d}` is not allowed in an uploaded configuration.')
        for rx, what in BANNED:
            if rx.search(line):
                raise Rejected(f'`{name}` line {lineno}: {what} is not allowed in an uploaded configuration.')
    if 'incbin' in text.lower():
        raise Rejected(f'`{name}`: .incbin is not allowed in an uploaded configuration.')

def check_files(files):
    for name, text in files.items(): check_text(name, text)

def enabled(code, option):
    return re.search(rf'^[ \t]*#[ \t]*define[ \t]+{option}\b', code, re.M) is not None

def examples_dir(files):
    """The example folder the configuration names in CONFIG_EXAMPLES_DIR, or None."""
    for f in ('Configuration.h', 'Configuration_adv.h'):
        # Comments are blanked to skip a disabled line; the name is then read from the line itself
        code = strip_code(files.get(f, ''))
        m = re.search(r'^[ \t]*#[ \t]*define[ \t]+CONFIG_EXAMPLES_DIR\b', code, re.M)
        if not m: continue
        lineno = code.count('\n', 0, m.start())
        m = EXAMPLES_DIR_RE.match(files[f].replace('\r\n', '\n').split('\n')[lineno])
        if not m: continue
        parts = m.group(1).strip('/').split('/')
        # Only a plain folder path: it becomes part of a URL
        if all(p and p not in ('.', '..') and re.fullmatch(r'[\w .()+,&\'-]+', p) for p in parts):
            return '/'.join(parts)
    return None

def fetch_example(example, name, ref):
    """The text of a file of an example, or None if the example doesn't have it."""
    url = EXAMPLE_URL.format(ref=urllib.parse.quote(ref, safe=''), path=urllib.parse.quote(f'{example}/{name}'))
    req = urllib.request.Request(url, headers={'User-Agent': 'MarlinWebBuild'})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read(MAX_FILE + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404: return None
        raise Rejected(f"`{name}` wasn't attached, and the example's couldn't be downloaded ({e}). Please try again.")
    except OSError as e:
        raise Rejected(f"`{name}` wasn't attached, and the example's couldn't be downloaded ({e}). Please try again.")
    if len(raw) > MAX_FILE: return None
    return raw.decode('utf-8', errors='replace')

def check_screen_files(files, ref=None):
    """Refuse a configuration that enables a custom screen without its bitmap file, unless
    the example it names has the file: that's added to files.
    Returns (added names, their options, example)."""
    code = '\n'.join(strip_code(files.get(f, '')) for f in ('Configuration.h', 'Configuration_adv.h'))
    needed = []
    for option, name in SCREEN_FILES:
        if name in files or not enabled(code, option): continue
        # The FTDI EVE touch UI has its own boot screen and doesn't use _Bootscreen.h
        if name == '_Bootscreen.h' and enabled(code, 'TOUCH_UI_FTDI_EVE'): continue
        needed.append((option, name))
    if not needed: return [], [], None

    example = examples_dir(files) if ref else None
    missing = []
    for option, name in needed:
        text = fetch_example(example, name, ref) if example else None
        if text is None: missing.append(f'`{option}` is enabled, which needs a `{name}`')
        else: files[name] = text
    if missing:
        many = len(missing) > 1
        msg = ' and '.join(missing) + ', but none was attached'
        if example:
            msg += f", and the example your files name (`{example}`) doesn't have {'them' if many else 'one'}"
        raise Rejected(msg + '. Add the missing ' + ('files' if many else 'file') + ' to the zip, or disable the '
                       + ('options' if many else 'option') + '.')
    return [name for _, name in needed], [option for option, _ in needed], example

def strip_import(files):
    """Remove the import-2.1.x #error lines from Configuration.h. True if there were any."""
    lines = files.get(REQUIRED_FILE, '').splitlines(keepends=True)
    kept = [l for l in lines if not IMPORT_ERROR_RE.match(l)]
    if len(kept) == len(lines): return False
    files[REQUIRED_FILE] = ''.join(kept)
    return True

def save(files, out):
    out.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (out / name).write_text(text, encoding='utf-8', newline='')

def main(argv):
    try:
        if 3 <= len(argv) <= MAX_ZIPS + 2 and argv[0] == 'fetch':
            files, ignored, renamed = unpack_all([download(url) for url in argv[1:-1]])
            check_files(files)
            defaults, options, example = check_screen_files(files, os.environ.get('CONFIGS_REF'))
            imported = strip_import(files)
            save(files, Path(argv[-1]))
        elif len(argv) == 2 and argv[0] == 'check':
            d = Path(argv[1])
            files = {f: (d / f).read_text(errors='replace') for f in ALLOWED_FILES if (d / f).is_file()}
            ignored, renamed = [], []
            check_files(files)
            defaults, options, example = check_screen_files(files)
            imported = strip_import(files)
        else:
            sys.exit(__doc__)
    except Rejected as e:
        sys.exit(str(e))
    except OSError as e:
        sys.exit(f"The attachment couldn't be downloaded ({e}).")
    print(json.dumps({'files': sorted(files), 'ignored': ignored[:20], 'renamed': renamed, 'import': imported,
                      'defaults': defaults, 'options': options, 'example': example}))

if __name__ == '__main__':
    main(sys.argv[1:])
