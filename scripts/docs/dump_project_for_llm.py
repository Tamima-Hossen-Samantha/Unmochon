"""
Dump the whole project as a single markdown file for LLM context.

Produces:
  1. A tree of all folders and files (with sizes)
  2. The content of every code/config/doc file inline

Skips noise: caches, binaries, model weights, large data files.

Usage:
  python scripts/docs/dump_project_for_llm.py
  python scripts/docs/dump_project_for_llm.py --tree-only
  python scripts/docs/dump_project_for_llm.py --out other_name.md
"""
from __future__ import annotations
import argparse
from pathlib import Path
from datetime import datetime

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = PROJECT_ROOT / "docs" / "project_dump.md"

# Folders to skip completely (name match, anywhere in tree)
SKIP_DIRS = {
    "__pycache__", ".conda", ".git", "node_modules", ".vscode",
    ".idea", "cache", "hf", "chromedb_v3", "chromedb_v3_backup",
    "chromedb_v2", "models--BAAI--bge-m3", ".pytest_cache", "venv",
    ".venv", "env", "dist", "build", ".ipynb_checkpoints",
    "raw_pdfs",  # too big, binary
    "processed_jsonl",  # huge clause data
    "govkg",  # pickles + large JSON exports
    "ollama_models",
    "hf_cache",
    "unmochon_env",
}

# File extensions to include content for
TEXT_EXTS = {
    ".py", ".md", ".txt", ".toml", ".yaml", ".yml", ".cfg", ".ini",
    ".bat", ".sh", ".ps1", ".env", ".gitignore", ".editorconfig",
    ".html", ".css", ".js", ".ts", ".jsx", ".tsx",
}

# File extensions to list in tree but skip content
LIST_ONLY_EXTS = {
    ".json", ".csv", ".jsonl", ".xlsx", ".xls", ".pdf",
    ".pkl", ".pickle", ".bin", ".safetensors", ".onnx",
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico",
    ".zip", ".tar", ".gz", ".7z",
}

# Include content for these specific JSON files (small + important)
INCLUDE_JSON_NAMES = {
    "test_questions.json",
    "package.json",
    "manifest.json",
    "tsconfig.json",
    "contradictions_seed.json",
}

MAX_FILE_BYTES = 100_000  # 100 KB per file content
MAX_INLINE_JSON_BYTES = 30_000


def should_skip_dir(path: Path) -> bool:
    return path.name in SKIP_DIRS or path.name.startswith(".")


def fmt_size(n: int) -> str:
    for unit in ["B", "KB", "MB", "GB"]:
        if n < 1024:
            return f"{n:.1f}{unit}" if unit != "B" else f"{n}{unit}"
        n /= 1024
    return f"{n:.1f}TB"


def walk_tree(root: Path, prefix: str = "", lines=None):
    if lines is None:
        lines = []
    entries = sorted(
        [e for e in root.iterdir() if not should_skip_dir(e)],
        key=lambda p: (not p.is_dir(), p.name.lower()),
    )
    for i, entry in enumerate(entries):
        is_last = i == len(entries) - 1
        connector = "└── " if is_last else "├── "
        if entry.is_dir():
            lines.append(f"{prefix}{connector}{entry.name}/")
            extension = "    " if is_last else "│   "
            walk_tree(entry, prefix + extension, lines)
        else:
            try:
                size = fmt_size(entry.stat().st_size)
            except OSError:
                size = "?"
            lines.append(f"{prefix}{connector}{entry.name}  ({size})")
    return lines


def collect_files(root: Path):
    """Return (text_files, listed_files) in sorted relative order."""
    text_files = []
    listed = []
    for path in sorted(root.rglob("*")):
        if any(p.name in SKIP_DIRS or p.name.startswith(".")
               for p in path.parents if p != root):
            continue
        if path.is_dir() and should_skip_dir(path):
            continue
        if not path.is_file():
            continue
        ext = path.suffix.lower()
        if ext in TEXT_EXTS:
            text_files.append(path)
        elif ext == ".json" and path.name in INCLUDE_JSON_NAMES:
            text_files.append(path)
        elif ext in LIST_ONLY_EXTS:
            listed.append(path)
    return text_files, listed


def read_safe(path: Path, max_bytes: int) -> tuple[str, str]:
    """Return (content, note). Truncates oversized files."""
    try:
        size = path.stat().st_size
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read(max_bytes + 1)
        if len(content) > max_bytes:
            return content[:max_bytes], f"[TRUNCATED — file is {fmt_size(size)}, showing first {fmt_size(max_bytes)}]"
        return content, ""
    except Exception as e:
        return "", f"[ERROR reading: {e}]"


def code_fence_lang(path: Path) -> str:
    ext = path.suffix.lower()
    return {
        ".py": "python", ".md": "markdown", ".json": "json",
        ".yaml": "yaml", ".yml": "yaml", ".toml": "toml",
        ".bat": "batch", ".sh": "bash", ".ps1": "powershell",
        ".html": "html", ".css": "css", ".js": "javascript",
        ".ts": "typescript", ".tsx": "tsx", ".jsx": "jsx",
    }.get(ext, "text")


def main(args):
    root = PROJECT_ROOT
    out_path = Path(args.out) if args.out else DEFAULT_OUT
    out_path.parent.mkdir(parents=True, exist_ok=True)

    print(f"Walking {root} ...")
    tree_lines = walk_tree(root)
    text_files, listed_files = collect_files(root)
    print(f"  {len(tree_lines)} tree entries")
    print(f"  {len(text_files)} text/code files will be inlined")
    print(f"  {len(listed_files)} binary/data files will be listed only")

    lines = []
    lines.append(f"# Unmochon Project Dump")
    lines.append("")
    lines.append(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"Root: `{root}`")
    lines.append("")
    lines.append("This file is a complete snapshot of the project source. Paste this into an LLM session to give it full context. Tree is below, followed by the content of every code/config/doc file. Large data files, PDFs, model weights, and caches are listed but not included.")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 1. Folder Tree")
    lines.append("")
    lines.append("```")
    lines.append(f"{root.name}/")
    lines.extend(tree_lines)
    lines.append("```")
    lines.append("")

    if not args.tree_only:
        lines.append("---")
        lines.append("")
        lines.append("## 2. File Contents")
        lines.append("")
        lines.append(f"Showing content for {len(text_files)} files. Max {fmt_size(MAX_FILE_BYTES)} per file.")
        lines.append("")
        for path in text_files:
            rel = path.relative_to(root).as_posix()
            size = path.stat().st_size
            max_b = MAX_INLINE_JSON_BYTES if path.suffix.lower() == ".json" else MAX_FILE_BYTES
            content, note = read_safe(path, max_b)
            lines.append(f"### `{rel}` ({fmt_size(size)})")
            if note:
                lines.append("")
                lines.append(f"_{note}_")
            lines.append("")
            lines.append(f"```{code_fence_lang(path)}")
            lines.append(content.rstrip())
            lines.append("```")
            lines.append("")

        if listed_files:
            lines.append("---")
            lines.append("")
            lines.append("## 3. Binary / Data Files (not inlined)")
            lines.append("")
            lines.append("These exist in the project but their content is not included (too big or binary).")
            lines.append("")
            for path in listed_files:
                rel = path.relative_to(root).as_posix()
                try:
                    size = fmt_size(path.stat().st_size)
                except OSError:
                    size = "?"
                lines.append(f"- `{rel}` ({size})")

    out_text = "\n".join(lines) + "\n"
    out_path.write_text(out_text, encoding="utf-8")
    print(f"\nWrote {out_path}")
    print(f"  Size: {fmt_size(out_path.stat().st_size)}")
    print(f"  Lines: {out_text.count(chr(10))}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", default=None, help="output path (default: docs/project_dump.md)")
    p.add_argument("--tree-only", action="store_true", help="skip file contents, tree only")
    args = p.parse_args()
    main(args)