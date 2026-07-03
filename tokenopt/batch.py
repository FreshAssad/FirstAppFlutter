"""Batch and watch: run whole folders through the pipe engine.

The design centerpiece is the per-file **status taxonomy** — "already clean"
is an honest outcome, not a failure, and downstream pipelines (cron, n8n)
must be able to tell the difference from data instead of guessing from logs:

    compressed       savings >= --min-savings
    converted        savings below threshold, but the format change is itself
                     the value (binary PDF/DOCX -> Markdown, JSON -> TOON)
    already_optimal  processed fine; nothing worth changing
    skipped          intentionally not processed (unknown/binary file type)
    error            a real failure (corrupt input, unreadable file)

Exit-code contract (enforced by the CLI): 0 = no errors — already_optimal
and skipped are success; 1 = at least one error.

Watch mode is a deterministic poll (stdlib only, no watchdog): each sweep
compares (mtime_ns, size) signatures against a state file in the output
directory, so restarts never reprocess unchanged files.
"""
from __future__ import annotations

import fnmatch
import json
import os
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

from .detect import detect

STATE_FILENAME = ".tokenopt-watch.json"

# Statuses where the *format change* is the value even at low token savings.
_CONVERT_VALUE_CATEGORIES = {"doc", "data"}
# Categories whose output is plain text regardless of source extension.
_TXT_CATEGORIES = {"email", "transcript"}

_DEFAULT_SKIP_DIRS = {
    ".git", "__pycache__", ".venv", "venv", "node_modules", ".mypy_cache",
    ".pytest_cache", ".idea", ".vscode", "dist", "build", ".tox",
}


@dataclass
class FileOutcome:
    path: str  # source path, relative to the input dir
    status: str  # compressed | converted | already_optimal | skipped | error
    category: str = ""
    out: str | None = None  # written output path, relative to the out dir
    before_tokens: int = 0
    after_tokens: int = 0
    pct_saved: float = 0.0
    note: str = ""

    def as_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)


# --------------------------------------------------------------------------- #
# File discovery
# --------------------------------------------------------------------------- #
def iter_files(root: Path):
    """Yield files under root, respecting .gitignore inside a git repo."""
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "ls-files", "--cached", "--others",
             "--exclude-standard"],
            capture_output=True, text=True, timeout=15,
        )
        if out.returncode == 0 and out.stdout.strip():
            for line in out.stdout.splitlines():
                p = root / line
                if p.is_file():
                    yield p
            return
    except Exception:
        pass
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _DEFAULT_SKIP_DIRS]
        for fn in filenames:
            yield Path(dirpath) / fn


def _is_under(path: Path, ancestor: Path) -> bool:
    try:
        path.resolve().relative_to(ancestor.resolve())
        return True
    except ValueError:
        return False


def _matches_glob(rel: Path, patterns: list[str] | None) -> bool:
    if not patterns:
        return True
    return any(
        fnmatch.fnmatch(rel.name, pat) or fnmatch.fnmatch(str(rel), pat)
        for pat in patterns
    )


def scan_files(input_dir: Path, out_dir: Path, glob: list[str] | None = None) -> list[Path]:
    """All processable files under input_dir, excluding the out dir and state file."""
    files = []
    for p in iter_files(input_dir):
        if _is_under(p, out_dir):
            continue
        if p.name == STATE_FILENAME:
            continue
        rel = p.relative_to(input_dir)
        if not _matches_glob(rel, glob):
            continue
        files.append(p)
    return sorted(files)


# --------------------------------------------------------------------------- #
# Output naming
# --------------------------------------------------------------------------- #
def _data_ext(output: str) -> str:
    """Pick an extension matching what the data compressor actually emitted."""
    s = output.lstrip()
    if s[:1] in "{[":
        return ".json"  # fallback guard chose compact JSON
    first = s.splitlines()[0] if s else ""
    if "," in first and ":" not in first:
        return ".csv"
    return ".toon"


def out_relpath(rel: Path, category: str, output: str, *, disambiguate: bool = False) -> Path:
    """Output path for a source file.

    With ``disambiguate`` the new extension is appended to the full source
    name (``x.eml`` -> ``x.eml.txt``) instead of replacing the suffix — used
    when several sources share a stem and would otherwise silently overwrite
    each other's output (``x.eml`` and ``x.srt`` both mapping to ``x.txt``).
    """
    if category == "doc":
        ext = ".md"
    elif category == "data":
        ext = _data_ext(output)
    elif category in _TXT_CATEGORIES:
        ext = ".txt"
    else:
        return rel  # code / prose keep their name (always unique per source)
    if disambiguate:
        return rel.with_name(rel.name + ext)
    return rel.with_suffix(ext)


def dup_stem_keys(rels: list[Path]) -> set[tuple[str, str]]:
    """(parent, stem) pairs shared by more than one scanned source file."""
    seen: dict[tuple[str, str], int] = {}
    for rel in rels:
        key = (str(rel.parent), rel.stem)
        seen[key] = seen.get(key, 0) + 1
    return {k for k, n in seen.items() if n > 1}


# --------------------------------------------------------------------------- #
# Per-file processing
# --------------------------------------------------------------------------- #
def process_one(
    src: Path,
    rel: Path,
    out_dir: Path,
    *,
    model: str = "gpt-4o",
    min_savings: float = 2.0,
    copy_unchanged: bool = False,
    data_format: str = "toon",
    doc_backend: str = "markitdown",
    disambiguate: bool = False,
) -> FileOutcome:
    try:
        data = src.read_bytes()
    except OSError as exc:
        return FileOutcome(str(rel), "error", note=str(exc))

    category = detect(str(src), data)
    if category == "unknown":
        return FileOutcome(str(rel), "skipped", category,
                           note="unknown/binary file type")

    from .pipe import run as pipe_run

    try:
        result = pipe_run(
            str(src), data, model=model,
            data_format=data_format, doc_backend=doc_backend,
        )
    except Exception as exc:
        return FileOutcome(str(rel), "error", category, note=str(exc))

    rep = result.report
    o_rel = out_relpath(rel, result.category, result.output, disambiguate=disambiguate)
    format_changed = (
        result.category in _CONVERT_VALUE_CATEGORIES
        and o_rel.suffix != rel.suffix
    )

    if rep.pct >= min_savings:
        status = "compressed"
    elif format_changed:
        status = "converted"
    else:
        status = "already_optimal"

    wrote: str | None = None
    if status in ("compressed", "converted"):
        target = out_dir / o_rel
        target.parent.mkdir(parents=True, exist_ok=True)
        text = result.output
        target.write_text(text if text.endswith("\n") else text + "\n",
                          encoding="utf-8")
        wrote = str(o_rel)
    elif status == "already_optimal" and copy_unchanged:
        target = out_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)
        wrote = str(rel)

    return FileOutcome(
        path=str(rel), status=status, category=result.category, out=wrote,
        before_tokens=rep.before, after_tokens=rep.after,
        pct_saved=round(rep.pct, 2), note="; ".join(result.warnings),
    )


# --------------------------------------------------------------------------- #
# Batch
# --------------------------------------------------------------------------- #
def run_batch(
    input_dir: str | Path,
    out_dir: str | Path,
    *,
    glob: list[str] | None = None,
    workers: int = 4,
    **process_kwargs,
) -> list[FileOutcome]:
    input_dir = Path(input_dir)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    files = scan_files(input_dir, out_dir, glob)
    pairs = [(p, p.relative_to(input_dir)) for p in files]
    dups = dup_stem_keys([rel for _, rel in pairs])

    def work(pair):
        src, rel = pair
        dis = (str(rel.parent), rel.stem) in dups
        return process_one(src, rel, out_dir, disambiguate=dis, **process_kwargs)

    workers = max(1, workers)
    if workers == 1 or len(pairs) <= 1:
        outcomes = [work(p) for p in pairs]
    else:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            outcomes = list(ex.map(work, pairs))

    outcomes.sort(key=lambda o: o.path)
    return outcomes


def summarize(outcomes: list[FileOutcome]) -> str:
    counts = {"compressed": 0, "converted": 0, "already_optimal": 0,
              "skipped": 0, "error": 0}
    before = after = 0
    for o in outcomes:
        counts[o.status] = counts.get(o.status, 0) + 1
        before += o.before_tokens
        after += o.after_tokens
    pct = (1 - after / before) * 100 if before else 0.0
    return (
        f"[token-opt] batch: {counts['compressed']} compressed, "
        f"{counts['converted']} converted, "
        f"{counts['already_optimal']} already optimal, "
        f"{counts['skipped']} skipped, {counts['error']} errors "
        f"({before:,} -> {after:,} tokens, -{pct:.1f}%)"
    )


def has_errors(outcomes: list[FileOutcome]) -> bool:
    return any(o.status == "error" for o in outcomes)


# --------------------------------------------------------------------------- #
# Watch (one sweep at a time; the CLI owns the loop)
# --------------------------------------------------------------------------- #
def _load_state(state_path: Path) -> dict:
    try:
        return json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_state(state_path: Path, state: dict) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, state_path)


def watch_sweep(
    input_dir: str | Path,
    out_dir: str | Path,
    *,
    glob: list[str] | None = None,
    settle_seconds: float = 0.5,
    **process_kwargs,
) -> list[FileOutcome]:
    """One polling pass: process files that are new or changed since the last
    sweep (per the state file), skip files still being written (settle window),
    persist the updated state, and return the outcomes."""
    input_dir = Path(input_dir)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    state_path = out_dir / STATE_FILENAME
    state = _load_state(state_path)

    outcomes: list[FileOutcome] = []
    now = time.time()
    scanned = scan_files(input_dir, out_dir, glob)
    # Collision naming is computed over the FULL scan set (not just changed
    # files) so names stay stable across sweeps once a sibling stem exists.
    dups = dup_stem_keys([p.relative_to(input_dir) for p in scanned])
    for src in scanned:
        rel = src.relative_to(input_dir)
        try:
            st = src.stat()
        except OSError:
            continue  # vanished between scan and stat
        sig = [st.st_mtime_ns, st.st_size]
        if state.get(str(rel)) == sig:
            continue
        if settle_seconds and (now - st.st_mtime) < settle_seconds:
            continue  # possibly mid-write; next sweep will catch it
        dis = (str(rel.parent), rel.stem) in dups
        outcomes.append(process_one(src, rel, out_dir, disambiguate=dis, **process_kwargs))
        state[str(rel)] = sig

    _save_state(state_path, state)
    return outcomes
