from collections.abc import Iterator

MAX_LINES = 80
MAX_CHARS = 3000


def sections(lines: list[str], symbols: list[dict]) -> Iterator[tuple[int, int, dict]]:
    # A nested definition owns its lines. Resume the parent after its last child.
    stack = [symbols[0]]
    start = 1
    for symbol in symbols[1:]:
        first = symbol.get("decorator_line", symbol["start_line"])
        while len(stack) > 1 and stack[-1]["end_line"] < first:
            parent = stack.pop()
            yield start, parent["end_line"], parent
            start = parent["end_line"] + 1
        yield start, first - 1, stack[-1]
        stack.append(symbol)
        start = first
    while len(stack) > 1:
        parent = stack.pop()
        yield start, parent["end_line"], parent
        start = parent["end_line"] + 1
    yield start, len(lines), stack[0]


def code_chunks(source: str, analysis: dict) -> Iterator[dict]:
    lines = source.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if not analysis["symbols"]:
        return

    dependencies = []
    for symbol in analysis["symbols"]:
        dependencies.extend((item["start_line"], item["statement"]) for item in symbol["imports"])
        dependencies.extend((item["start_line"], item["name"]) for item in symbol["calls"])
        dependencies.extend((symbol["start_line"], base) for base in symbol["bases"])
    dependencies.sort()

    dep = 0
    for start, end, symbol in sections(lines, analysis["symbols"]):
        while start <= end:
            if not lines[start - 1].strip():
                start += 1
                continue
            last = start
            length = len(lines[start - 1])
            blank = None
            while last < end and last - start + 1 < MAX_LINES:
                length += 1 + len(lines[last])
                if length > MAX_CHARS:
                    break
                if not lines[last].strip():
                    blank = last
                last += 1
            if last < end and blank is not None:
                last = blank
            while last > start and not lines[last - 1].strip():
                last -= 1

            references = []
            while dep < len(dependencies) and dependencies[dep][0] <= last:
                references.append(dependencies[dep][1])
                dep += 1
            yield {
                "symbol": symbol["name"], "symbol_type": symbol["kind"],
                "start_line": start, "end_line": last, "language": "python",
                "dependencies": list(dict.fromkeys(references)),
                "content": "\n".join(lines[start - 1:last]),
            }
            start = last + 1
