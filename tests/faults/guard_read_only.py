"""Planted faults for the guard rule that tells a read of a protected path from a write (bin/plant-faults).

    bin/plant-faults tests/faults/guard_read_only.py

Each fault is one wrong line in `_read_only_literals`, `_parse_read_only` or
`_is_read_open` of the unattended guard. A fault that no test catches is a way to write a protected file
that the guard reads as a read. When a line here no longer matches the hook, the
tool says so and stops: write the fault again from the new code.
"""

TESTS = ['tests/test_injection_controls.py::test_guard_tells_a_read_of_a_protected_path_from_a_write']
COPY = ['pyproject.toml', '.claude/hooks/guard-unattended.py', 'bin/repair-queue', 'security',
        'tests/conftest.py', 'tests/test_injection_controls.py']
G = '.claude/hooks/guard-unattended.py'
CALL = 'isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "open"'
MODES = 'modes = call.args[1:] + [k.value for k in call.keywords if k.arg == "mode"]'
NAME = '        if name in attrs or _word_in(name, texts):'
USES = 'return all(_is_read_open(parent.get(use), use) for use in loads.get(name, []))'
BOUND = 'if name == "open" or (name == "*" and isinstance(node, ast.alias)):'
FAULTS = [
    ('a write mode counts as a read', G,
     'READ_MODES = frozenset({"r", "rb", "rt"})',
     'READ_MODES = frozenset({"r", "rb", "rt", "w", "a", "r+"})'),
    ('an opener is a read keyword', G,
     '"newline", "buffering"})',
     '"newline", "buffering", "opener"})'),
    ('a ** keyword set is accepted', G,
     'if any(k.arg not in READ_OPEN_KEYWORDS for k in call.keywords):',
     'if any(k.arg and k.arg not in READ_OPEN_KEYWORDS for k in call.keywords):'),
    ('a mode in a variable counts as a read', G,
     'return all(isinstance(m, ast.Constant) and m.value in READ_MODES for m in modes)',
     'return all(not isinstance(m, ast.Constant) or m.value in READ_MODES for m in modes)'),
    ('the mode keyword is not read', G, MODES, 'modes = call.args[1:]'),
    ('the positional mode is not read', G, MODES, 'modes = [k.value for k in call.keywords if k.arg == "mode"]'),
    ('any call with the name is a read', G, CALL,
     'isinstance(call, ast.Call) and isinstance(call.func, ast.Name)'),
    ('a method named open is the builtin', G, CALL,
     'isinstance(call, ast.Call) and getattr(call.func, "id", getattr(call.func, "attr", "")) == "open"'),
    ('the file position is not checked', G,
     '    if not call.args or call.args[0] is not arg:\n',
     '    if not call.args:\n'),
    ('a bound open is not seen', G, BOUND, 'if name == "*" and isinstance(node, ast.alias):'),
    ('a star import is not seen', G, BOUND, 'if name == "open":'),
    ('an attribute store of open is skipped', G,
     '            attrs.add(node.attr)\n            if loaded:\n                continue\n',
     '            attrs.add(node.attr)\n            continue\n'),
    ('a store of the name open is a load', G,
     '        if isinstance(node, ast.Name) and loaded:\n',
     '        if isinstance(node, ast.Name):\n'),
    ('the word open in a string is not seen', G,
     '    if _word_in("open", texts):\n        return frozenset()\n',
     ''),
    ('a bytes literal is not read', G,
     '            elif isinstance(node.value, bytes):\n                texts.append(node.value.decode("latin-1"))\n',
     ''),
    ('the name in a string is not seen', G, NAME, '        if name in attrs:'),
    ('the name as an attribute is not seen', G, NAME, '        if _word_in(name, texts):'),
    ('one read use of the name is enough', G, USES,
     'return any(_is_read_open(parent.get(use), use) for use in loads.get(name, []))'),
    ('each use of the name is a read', G, USES, 'return True'),
    ('a chained assignment is the plain shape', G,
     'if isinstance(holder, ast.Assign) and holder.value is const and len(holder.targets) == 1:',
     'if isinstance(holder, ast.Assign) and holder.value is const:'),
    ('a target of any kind is a name', G,
     'return isinstance(target, ast.Name) and only_read(target.id)',
     'return not isinstance(target, ast.Name) or only_read(target.id)'),
    ('each other place of a literal is a read', G,
     '            return isinstance(target, ast.Name) and only_read(target.id)\n        return False\n',
     '            return isinstance(target, ast.Name) and only_read(target.id)\n        return True\n'),
    ('one read of the literal is enough', G,
     'if all(read_use(n) for n in nodes))',
     'if any(read_use(n) for n in nodes))'),
    ('the read-only set is not used', G,
     '    for path in _script_paths(script, read_only):',
     '    for path in _script_paths(script):'),
    ('each protected path can be read-only', G,
     'read_only = _read_only_literals(written) & logs if logs else frozenset()',
     'read_only = _read_only_literals(written)'),
    ('each .jsonl file of a project folder is a transcript', G,
     '[^/]+/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\\.jsonl$")',
     '.+\\.jsonl$")'),
    ('a transcript is found by its text, not by its place', G,
     'if SESSION_LOG.search(_expand(path, cwd))}',
     'if SESSION_LOG.search(path)}'),
    ('a dead child gives its list', G,
     'found = json.loads(r.stdout) if r.returncode == 0 else []',
     'found = json.loads(r.stdout)'),
    ('an answer that is not a list is read', G,
     '    if not isinstance(found, list):\n        return frozenset()\n',
     ''),
    ('an item that is not text is kept', G,
     'return frozenset(x for x in found if isinstance(x, str))',
     'return frozenset(found)'),
    ('a child that hangs stops the guard', G,
     'except (OSError, ValueError, subprocess.SubprocessError):',
     'except (OSError, ValueError):'),
    ('an answer that is not JSON stops the guard', G,
     'except (OSError, ValueError, subprocess.SubprocessError):',
     'except (OSError, subprocess.SubprocessError):'),
    ('the skip of a read-only literal is off', G,
     '        if body in read_only:\n            continue\n',
     ''),
]
