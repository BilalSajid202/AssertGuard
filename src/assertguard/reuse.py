"""Build the tree of one file from the parsed tree of a similar one.

Most functions in a changed test file are identical in both snapshots, and
parsing dominates a large scan. A function or class whose lines occur verbatim in
an already parsed file is known to be a complete statement. The rest is parsed in
pieces, each of which must be complete on its own. By induction every piece
starts where a statement may start, so the pieces form the same tree as the whole
file. Whenever a condition fails the caller parses the whole file instead.
"""

from __future__ import annotations

import ast
import copy

_BLOCKS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _shifted(nodes: list, offset: int) -> list:
    """Copy only the outermost nodes. Locations of inner nodes are read with the offset of the unit."""
    result = []
    for node in nodes:
        node = copy.copy(node)
        node.lineno += offset
        node.end_lineno += offset
        result.append(node)
    return result


def _moved(nodes: list, offset: int) -> list:
    """Copy completely. Class headers and class attributes are inspected node by node."""
    return [ast.increment_lineno(copy.deepcopy(node), offset) for node in nodes]


def _clone(node, offset: int):
    """Copy the outline with new line numbers. Function bodies are shared and carry the offset."""
    result = copy.copy(node)
    result.lineno += offset
    result.end_lineno += offset
    result.decorator_list = _shifted(node.decorator_list, offset)
    if isinstance(node, ast.ClassDef):
        result.bases = _moved(node.bases, offset)
        result.keywords = _moved(node.keywords, offset)
        result.body = [_clone(item, offset) if isinstance(item, _BLOCKS) else _moved([item], offset)[0] for item in node.body]
    else:
        result.line_offset = getattr(node, "line_offset", 0) + offset
    return result


def rebuild(lines: list[bytes], donor_lines: list[bytes], donor: ast.Module) -> ast.Module | None:
    """Return the tree for ``lines``, or None when it must be parsed as a whole."""
    if any(b"coding" in line for line in (*lines[:2], *donor_lines[:2])):
        return None  # an encoding declaration changes how the bytes are read
    if donor_lines[0].startswith(b"\xef\xbb\xbf"):
        return None  # a byte order mark is only valid at the start of a file
    known: dict[bytes, list[tuple[int, int, ast.stmt]]] = {}
    for node in donor.body:
        if isinstance(node, _BLOCKS):
            first = min([node.lineno, *(d.lineno for d in node.decorator_list)]) - 1
            last = node.end_lineno
            if donor_lines[first][:1].strip() and not donor_lines[last - 1].rstrip().endswith(b"\\"):
                known.setdefault(donor_lines[first], []).append((first, last, node))
    if not known:
        return None
    body: list[ast.stmt] = []
    pending = position = 0

    def flush(end: int) -> None:
        if any(line.strip() for line in lines[pending:end]):
            if lines[end - 1].endswith(b"\\"):
                raise SyntaxError("the statement may continue in the next piece")
            # Leading blank lines keep the line numbers.
            tail = b"" if end == len(lines) else b"\n"
            body.extend(ast.parse(b"\n" * pending + b"\n".join(lines[pending:end]) + tail).body)

    try:
        while position < len(lines):
            for first, last, node in known.get(lines[position], ()):
                end = position + last - first
                if lines[position:end] == donor_lines[first:last] and _ends_block(lines, end):
                    flush(position)
                    body.append(_clone(node, position - first))
                    pending = position = end
                    break
            else:
                position += 1
        flush(len(lines))
    except (SyntaxError, ValueError):
        return None
    return ast.Module(body, [])


def _ends_block(lines: list[bytes], position: int) -> bool:
    """The next code line must not be indented, or it would still belong to the block."""
    for line in lines[position:]:
        text = line.strip()
        if text and not text.startswith(b"#"):
            return not line[:1].isspace()
    return True
