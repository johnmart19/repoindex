"""Importable multi-tree build/query operations; no CLI parsing or process exits."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
from .configuration import config, selected, contained, selected_paths, normalized_path, normalize_extensions
from .bundles import FORMAT, MAX_PART, MAX_RAW_PART, MAX_DB, digest, lock, atomic_json, pack, manifest, cached_db, ensure_db
from .database import open_db_required, prepare_search, files_sql
from .scanner import build_index
from .verification import verify

def implementation_exclusions(root, tree):
    """Tree-relative prefixes from workspace-relative ``implementation_exclude``."""
    prefixes = []
    for item in config(root).get("implementation_exclude", []):
        item = normalized_path(root, item)
        if item.startswith(tree + "/"):
            prefixes.append(item[len(tree) + 1:])
    return prefixes


def local_prefixes(tree, prefixes):
    local = []
    for prefix in prefixes:
        prefix = prefix.replace("\\", "/").strip("/")
        if prefix == tree:
            local.append("")
        elif prefix.startswith(tree + "/"):
            local.append(prefix[len(tree) + 1:])
    return local


def build(root, tree, jobs=8, chunk_bytes=MAX_RAW_PART):
    source = contained(root, tree)
    if not source.is_dir():
        raise ValueError("Missing source tree " + tree)
    started = time.monotonic()
    with lock(root, tree) as cache:
        with tempfile.TemporaryDirectory(prefix="build-", dir=cache) as temp:
            db = Path(temp) / "index.db"
            build_index(source, db_path=db, jobs=jobs,
                        ignores=config(root).get("ignore", ["out", "__pycache__"]))
            from . import implementations as implementation_index
            with closing(sqlite3.connect(db)) as writer:
                implementation_index.build(writer, source, config(root).get("implementation_extensions", implementation_index.EXTENSIONS),
                                           implementation_exclusions(root, tree))
            result = pack(db, contained(root, "index/" + tree), tree, chunk_bytes)
    return {"tree": tree, "elapsed_seconds": round(time.monotonic() - started, 3),
            "database_bytes": result["database_bytes"], "compressed_bytes": sum(x["bytes"] for x in result["parts"]),
            "chunks": len(result["parts"]), "metadata": result["metadata"]}


def query(root, names, mode, pattern, limit=40, prefixes=None, context=0, max_chars=400, collapse=True,
          exts=None, exclude_prefixes=None):
    """Global limit across selected trees; paths always relative to the workspace.

    collapse (default) folds identical copies into one record carrying ``copies``
    and ``other_paths``: same body for impl, same kind/declaration for symbol."""
    if limit < 1 or mode not in ("files", "symbol", "impl"):
        raise ValueError("Positive limit and files/symbol/impl mode required")
    exts = normalize_extensions(exts)
    ext_set = set(exts) if exts else None
    names = selected(root, names)
    prefixes = selected_paths(root, config(root), names, prefixes=prefixes)
    excluded = [normalized_path(root, p) for p in (exclude_prefixes or ())]
    count = 0
    for tree in names:
        local = local_prefixes(tree, prefixes)
        if not local:
            continue
        local_excluded = local_prefixes(tree, excluded)
        if "" in local_excluded:
            continue
        db = open_db_required(str(ensure_db(root, tree)))
        try:
            if mode == "impl":
                from . import implementations as implementation_index
                for row in implementation_index.search(db, pattern, local, context, max_chars, collapse,
                                                       exts=exts, exclude_prefixes=local_excluded):
                    if count == limit:
                        print("More matches exist; narrow the tree/scope or raise --limit.", file=sys.stderr)
                        return
                    count += 1
                    row = dict(row)
                    row.update(tree=tree, path=tree + "/" + row["path"])
                    if "other_paths" in row:
                        row["other_paths"] = [tree + "/" + other for other in row["other_paths"]]
                    yield row
                continue
            if mode == "files":
                sql, params = files_sql(db, pattern, local, limit - count + 1,
                                        exts=exts, exclude_prefixes=local_excluded)
            else:
                conds, params = [], []
                for prefix in local:
                    if not prefix:
                        conds.append("1")
                    else:
                        conds.append("(path=? OR (path>=? AND path<?))")
                        params += [prefix, prefix + "/", prefix + "0"]
                where = "(" + " OR ".join(conds) + ")"
                for prefix in local_excluded:
                    where += " AND NOT (path=? OR (path>=? AND path<?))"
                    params += [prefix, prefix + "/", prefix + "0"]
                where += " AND name=?"
                params += [pattern]
                sql = "SELECT DISTINCT path,kind,decl FROM vsymbols WHERE " + where + " ORDER BY path,kind,decl"
                if not collapse and ext_set is None:
                    sql += " LIMIT ?"
                    params.append(limit - count + 1)
            rows = db.execute(sql, params)
            if mode == "symbol" and ext_set is not None:
                rows = (r for r in rows if os.path.splitext(r[0])[1].lower() in ext_set)
            if mode == "symbol" and collapse:
                groups = {}
                for path, kind, decl in rows:
                    groups.setdefault((kind, decl), []).append(path)
                rows = [(paths[0], kind, decl, paths) for (kind, decl), paths in
                        sorted(groups.items(), key=lambda item: item[1][0])]
            for row in rows:
                if count == limit:
                    print("More matches exist; narrow the tree/scope or raise --limit.", file=sys.stderr)
                    return
                result = {"tree": tree, "path": tree + "/" + row[0]}
                if mode == "symbol":
                    result.update(kind=row[1], declaration=row[2])
                    if len(row) > 3 and len(row[3]) > 1:
                        result.update(copies=len(row[3]) - 1, other_paths=[tree + "/" + p for p in row[3][1:4]])
                count += 1
                yield result
        finally:
            db.close()


def optimize(root, tree, implementations=False):
    """Upgrade auxiliary indexes, optionally ingesting complete implementation text."""
    original = manifest(root, tree)
    source = ensure_db(root, tree)
    if digest(source) != original["database_sha256"]:
        raise ValueError("Existing snapshot checksum mismatch")
    started = time.monotonic()
    with lock(root, tree) as cache:
        if manifest(root, tree)["database_sha256"] != original["database_sha256"]:
            raise ValueError("Snapshot changed during optimize; retry against the new snapshot")
        with tempfile.TemporaryDirectory(prefix="optimize-", dir=cache) as temp:
            db = Path(temp) / "index.db"
            reader = open_db_required(str(source))
            try:
                with closing(sqlite3.connect(db)) as writer:
                    reader.backup(writer)
            finally:
                reader.close()
            if implementations:
                from . import implementations as implementation_index
                with closing(sqlite3.connect(db)) as writer:
                    implementation_index.build(writer, contained(root, tree), config(root).get("implementation_extensions", implementation_index.EXTENSIONS),
                                               implementation_exclusions(root, tree))
            result = pack(db, contained(root, "index/" + tree), tree)
    return {"tree": tree, "elapsed_seconds": round(time.monotonic() - started, 3),
            "database_bytes": result["database_bytes"], "compressed_bytes": sum(x["bytes"] for x in result["parts"]),
            "backend": result["metadata"].get("search_backend"), "source_rescanned": bool(implementations), "inventory_reused": True,
            "implementation_files_read": int(result["metadata"].get("implementation_count", "0")) if implementations else 0}


def read_source(root, names, path, line=1, limit=40, max_chars=400, prefixes=None):
    from . import implementations as implementation_index
    implementation_index.validate_range(line, limit, max_chars)
    path = normalized_path(root, path)
    names = selected(root, names)
    prefixes = selected_paths(root, config(root), names, prefixes=prefixes)
    if not any(path == prefix.rstrip("/") or path.startswith(prefix.rstrip("/") + "/") for prefix in prefixes):
        return
    for tree in names:
        if not path.startswith(tree + "/"):
            continue
        relative = path[len(tree) + 1:]
        if ".." in Path(relative).parts or relative.startswith("/"):
            raise ValueError("Source path must be workspace-relative")
        db = open_db_required(str(ensure_db(root, tree)))
        try:
            result = implementation_index.read(db, relative, line, limit, max_chars)
            if result:
                result.update(tree=tree, path=path)
                yield result
        finally:
            db.close()


def main(argv=None):
    from .workspace_cli import main as cli_main
    return cli_main(argv)
