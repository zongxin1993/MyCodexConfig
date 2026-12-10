"""Recognize the limited shell grammar used by the workflow's read tools."""

import re
import shlex


def commands(text, *, compound=True):
    if not isinstance(text, str) or len(text) > 24000:
        return None
    parts = []
    start = 0
    index = 0
    quote = None
    word_start = True
    while index < len(text):
        char = text[index]
        if quote == "'":
            if char == quote:
                quote = None
        elif char == '\\':
            index += 1
            if index == len(text) or text[index] == '\n':
                return None
            word_start = False
        elif char in '$`':
            return None
        elif quote:
            if char == quote:
                quote = None
        elif char in "'\"":
            quote = char
            word_start = False
        elif char in '<>()' or (not compound and char in '#*?[]{}~'):
            return None
        elif char == '#' and word_start:
            part = text[start:index]
            if part.strip():
                parts.append(part)
            newline = text.find('\n', index)
            index = start = len(text) if newline < 0 else newline + 1
            continue
        elif char in '\n;&|':
            if not compound and char != '\n':
                return None
            part = text[start:index]
            has_command = bool(part.strip())
            if has_command:
                parts.append(part)
            if char in '&|':
                if not has_command or not text[index + 1:].strip():
                    return None
                if text[index:index + 2] in ('&&', '||'):
                    index += 1
                elif char == '&':
                    return None
            start = index + 1
            word_start = True
        else:
            word_start = char in ' \t'
        index += 1
    if quote:
        return None
    if text[start:].strip():
        parts.append(text[start:])
    try:
        return [shlex.split(part, comments=False) for part in parts]
    except ValueError:
        return None


ADDRESS = r'(?:[0-9]+|\$|/(?:\\[^\n]|[^/\\\n])*/)'
PRINT = re.compile(rf'[ \t]*(?:{ADDRESS}(?:[ \t]*,[ \t]*{ADDRESS})?[ \t]*)?p[ \t]*')


def sed_print(args):
    if args[:1] != ['-n']:
        return False
    explicit = args[1:2] == ['-e']
    script = 2 if explicit else 1
    if len(args) <= script:
        return False
    program = args[script].strip()
    while True:
        match = PRINT.match(program)
        if not match:
            return False
        if match.end() == len(program):
            break
        if program[match.end()] not in ';\n':
            return False
        program = program[match.end() + 1:]
    files = args[script + 1:]
    # An expanded filename must not be interpreted as another sed option.
    return files[:1] == ['--'] or all(name == '-' or name[:1] not in ('-', '*', '?', '[', '{') for name in files)
