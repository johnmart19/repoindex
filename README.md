# repoindex

Search for C and C++ source trees that are too big to scan every time. It reads them once into SQLite, then finds files, header symbols and code from that index. It runs on your computer, without a server or extra Python packages.

[Usage](docs/USAGE.md) · [Maintenance](docs/MAINTENANCE.md) · [Storage and guarantees](docs/FORMAT.md) · [Development](docs/DEVELOPMENT.md)

## Example

A workspace with two small source folders, `app` and `lib`. Where is an enum declared, who uses it, and what does the code do?

```console
$ repoindex workspace symbol ParserMode
lib/include/parser.h [enum] enum class ParserMode { Strict, Lenient };

$ repoindex workspace impl 'ParserMode::Strict'
app/src/main.cpp:4:     Parser parser(ParserMode::Strict);

$ repoindex workspace source lib/src/parser.cpp --line 5 --limit 3
lib/src/parser.cpp:5-7
5 | bool Parser::parse(const std::string& text) {
6 |     if (text.empty()) {
7 |         return mode_ == ParserMode::Lenient;
```

## Start

You need Linux or WSL, Python 3.8+ and SQLite 3.34+ with FTS5. Only `text` needs ripgrep.

1. Get the tool. It runs from its folder:

   ```bash
   git clone https://github.com/johnmart19/repoindex
   ```

2. Put `repoindex.json` in the folder above your source trees and name them:

   ```json
   {"trees": ["app", "lib"]}
   ```

3. Build the index once, then search from anywhere inside that folder:

   ```bash
   python3 /path/to/repoindex workspace index
   python3 /path/to/repoindex workspace files '*parser*'
   ```

For the short `repoindex` command, run `pipx install /path/to/repoindex`.

The index goes to `index/`, which you can commit and share. `.cache/repoindex/` is a local copy; keep it out of Git.

## Commands

All follow `repoindex workspace`.

| Command | What it does |
| --- | --- |
| `files` | Finds paths by part of the name or a glob |
| `symbol` | Finds a type, macro, function or global in headers by exact name |
| `impl` | Finds exact text in `.cpp` and `.cc` files |
| `source` | Prints a few lines of an indexed file |
| `text` | Searches the live files with ripgrep |
| `status`, `scopes` | Show what is indexed and the named search areas |
| `index` | Reads the sources again after they change |
| `implement`, `optimize` | Update only the code text or the path search |
| `restore`, `verify` | Unpack or check a saved index |
| `guide`, `benchmark` | Write a map of the trees, measure query time |

Narrow a search with `--tree`, `--scope`, `--path-prefix`, `--ext` or `--exclude-prefix`. `--json` prints JSON Lines. Older [single-tree commands](docs/LEGACY.md) still work.

## Limits

- The index is a snapshot. Searches never refresh it; run `index` after changes.
- `impl` matches text, comments included. It does not understand overloads.
- Header symbols come from simple parsing, so names made by macros are missed.
- Output stops at 20 results, 400 characters per excerpt and 12,000 bytes. Raise it with `--limit`, `--max-chars` and `--max-output-bytes`.

A large real use: [references_code](https://github.com/PocoF3Releases/references_code), Android sources with a ready index.

## License

[MIT](LICENSE)
