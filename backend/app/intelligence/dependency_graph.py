import ast
from collections import defaultdict
from contextlib import closing
from functools import lru_cache
from pathlib import PurePosixPath

import networkx as nx

from ..ingestion.repositories import repository_structure
from ..preferences import open_database


def module_name(path: str) -> str:
    parts = list(PurePosixPath(path).with_suffix("").parts)
    if parts[0] == "src":
        parts.pop(0)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def import_names(path: str, statement: str):
    # Parse the stored import statement only. Never import the package itself.
    node = ast.parse(statement).body[0]
    if isinstance(node, ast.Import):
        for item in node.names:
            first = item.name.split(".")[0]
            yield item.asname or first, item.name if item.asname else first, item.name
        return

    prefix = node.module or ""
    if node.level:
        package = module_name(path).split(".")
        if PurePosixPath(path).stem != "__init__":
            package.pop()
        if node.level > len(package):
            return
        prefix = ".".join(filter(None, [*package[:len(package) - node.level + 1], prefix]))
    for item in node.names:
        target = f"{prefix}.{item.name}"
        yield item.asname or item.name, target, target


def build_graph(files: list[dict]) -> nx.MultiDiGraph:
    graph = nx.MultiDiGraph()
    definitions = defaultdict(list)
    bindings = defaultdict(set)
    imports = []
    symbols = []
    skipped = []
    for file in files:
        path = file["path"]
        if file["error"]:
            skipped.append(path)
            continue
        module = module_name(path)
        for symbol in file["symbols"]:
            name = symbol["name"]
            key = f"{path}:{symbol['start_line']}:{name}"
            graph.add_node(key, file_path=path, symbol=name, kind=symbol["kind"],
                           start_line=symbol.get("decorator_line", symbol["start_line"]), end_line=symbol["end_line"])
            symbols.append((key, path, module, symbol))
            definitions[".".join(filter(None, [module, name]))].append(key)
            for item in symbol["imports"]:
                for alias, target, imported in import_names(path, item["statement"]):
                    bindings[path, name, alias].add(target)
                    imports.append((key, imported, item["start_line"]))

    unresolved = []

    def connect(source, target, relation, line, inferred=False, original=None):
        choices = definitions.get(target, [])
        if len(choices) != 1:
            unresolved.append({"source": source, "name": original or target, "relation": relation, "line": line})
            return
        graph.add_edge(source, choices[0], relation=relation, line=line,
                       confidence="inferred" if inferred else "static")

    for key, imported, line in imports:
        connect(key, imported, "imports", line)

    for key, path, module, symbol in symbols:
        name = symbol["name"]
        scope = name.split(".") if name else []
        references = [(call["name"], "calls", call["start_line"]) for call in symbol["calls"]]
        references.extend((base, "inherits", symbol["start_line"]) for base in symbol["bases"])
        for ref, relation, line in references:
            first, dot, tail = ref.partition(".")
            if symbol["kind"] == "method" and first in {"self", "cls"} and dot:
                method = tail.removeprefix("__class__().")
                target = ".".join([module, *scope[:-1], method]) if method.isidentifier() else None
                connect(key, target, relation, line, inferred=True, original=ref)
                continue

            # A bare name in a method does not implicitly refer to a sibling method.
            resolved = None
            for depth in range(len(scope), -1, -1):
                parent = ".".join(scope[:depth])
                prefix = ".".join(filter(None, [module, parent]))
                if definitions.get(prefix) and graph.nodes[definitions[prefix][0]]["kind"] == "class":
                    continue
                aliases = bindings.get((path, parent, first))
                if aliases:
                    if len(aliases) == 1:
                        resolved = next(iter(aliases)) + dot + tail
                    break
                if f"{prefix}.{first}" in definitions:
                    resolved = f"{prefix}.{ref}"
                    break
            connect(key, resolved, relation, line, original=ref)
    graph.graph["unresolved"] = unresolved
    graph.graph["skipped_files"] = skipped
    return graph


@lru_cache(maxsize=1)
def snapshot_graph(repository_id: int, commit_sha: str, indexed_at: str) -> nx.MultiDiGraph:
    files = repository_structure({"id": repository_id, "commit_sha": commit_sha})
    return build_graph(files)


def related_code(snapshot: dict, graph: nx.MultiDiGraph, path: str, line: int, limit: int) -> dict:
    candidates = [
        key for key, node in graph.nodes(data=True)
        if node["file_path"] == path and node["start_line"] <= line <= node["end_line"]
    ]
    if not candidates:
        raise LookupError("No indexed symbol at this location.")
    # A file and its first definition can both start at line one.
    key = max(candidates, key=lambda item: (graph.nodes[item]["start_line"], graph.nodes[item]["kind"] != "module"))
    center = graph.nodes[key]
    outgoing = [(target, edge, "outgoing") for _, target, edge in graph.out_edges(key, data=True)]
    incoming = [(source, edge, "incoming") for source, _, edge in graph.in_edges(key, data=True)]
    related = []
    seen = {key}
    with closing(open_database()) as database:
        # Show call sites and bases before broad module imports.
        neighbors = sorted(outgoing + incoming, key=lambda item: item[1]["relation"] == "imports")
        for other, edge, direction in neighbors:
            if other in seen:
                continue
            seen.add(other)
            node = graph.nodes[other]
            target_line = edge["line"] if direction == "incoming" else node["start_line"]
            row = database.execute(
                """SELECT start_line, end_line, content FROM code_chunks
                   WHERE repository_id=? AND commit_sha=? AND file_path=? AND symbol=?
                   ORDER BY CASE WHEN start_line<=? AND end_line>=? THEN 0 ELSE 1 END, start_line LIMIT 1""",
                (snapshot["id"], snapshot["commit_sha"], node["file_path"], node["symbol"],
                 target_line, target_line),
            ).fetchone()
            if row:
                related.append({**node, **edge, "direction": direction,
                                "start_line": row[0], "end_line": row[1], "content": row[2]})
            if len(related) == limit:
                break
    unknown = [item for item in graph.graph["unresolved"] if item["source"] == key]
    return {"center": center, "related": related, "unresolved": unknown,
            "total_related": len((set(graph.successors(key)) | set(graph.predecessors(key))) - {key})}
