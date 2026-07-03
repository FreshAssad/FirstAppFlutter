"""Batch/watch: status taxonomy, manifest, error isolation, idempotent sweeps."""
from __future__ import annotations

import json
import os
import subprocess
import time

import pytest
from typer.testing import CliRunner

from tokenopt.batch import (
    STATE_FILENAME,
    FileOutcome,
    has_errors,
    out_relpath,
    run_batch,
    scan_files,
    summarize,
    watch_sweep,
)
from tokenopt.cli import app

runner = CliRunner()

UNIFORM_JSON = (
    '{"orders":[{"id":1,"n":"Budi","t":250,"p":true},'
    '{"id":2,"n":"Sari","t":175,"p":false},'
    '{"id":3,"n":"Andi","t":90,"p":true}]}'
)
HTML = (
    "<html><body><nav>Home About</nav><h1>Laporan</h1>"
    "<p>Isi <b>penting</b>.</p><footer>Rahasia</footer></body></html>"
)
EML = "From: a@x\nSubject: S\n\nKonten baru di sini.\n> kutipan lama\n"


@pytest.fixture()
def corpus(tmp_path):
    src = tmp_path / "in"
    (src / "sub").mkdir(parents=True)
    (src / "orders.json").write_text(UNIFORM_JSON)
    (src / "sub" / "page.html").write_text(HTML)
    (src / "mail.eml").write_text(EML)
    (src / "clean.txt").write_text("halo dunia")  # nothing to clean
    return src


def _by_path(outcomes):
    return {o.path: o for o in outcomes}


# --------------------------------------------------------------------------- #
# batch core
# --------------------------------------------------------------------------- #
def test_batch_mixed_folder_statuses_and_outputs(corpus, tmp_path):
    out = tmp_path / "out"
    got = _by_path(run_batch(corpus, out))
    assert got["orders.json"].status == "compressed"
    assert got["orders.json"].out == "orders.toon"
    assert (out / "orders.toon").read_text().startswith("orders[3]{")
    assert got[os.path.join("sub", "page.html")].status == "compressed"
    assert (out / "sub" / "page.md").exists()  # structure mirrored
    assert got["clean.txt"].status == "already_optimal"
    assert not (out / "clean.txt").exists()  # not written without --copy-unchanged


def test_batch_error_isolation_and_exit_code(corpus, tmp_path):
    (corpus / "broken.json").write_text("{rusak")
    out = tmp_path / "out"
    outcomes = run_batch(corpus, out)
    got = _by_path(outcomes)
    assert got["broken.json"].status == "error"
    assert got["orders.json"].status == "compressed"  # others unaffected
    assert has_errors(outcomes)

    res = runner.invoke(app, ["batch", str(corpus), "--out", str(tmp_path / "o2"), "--quiet"])
    assert res.exit_code == 1


def test_batch_exit_zero_when_only_optimal_and_skipped(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "clean.txt").write_text("sudah rapi")
    (src / "blob.dat").write_bytes(b"\x00\xff\xfe\x01" * 16)
    res = runner.invoke(app, ["batch", str(src), "--out", str(tmp_path / "o"), "--quiet"])
    assert res.exit_code == 0  # already_optimal + skipped are NOT failures


def test_batch_unknown_binary_is_skipped(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "blob.dat").write_bytes(b"\x00\xff\xfe\x01" * 16)
    got = _by_path(run_batch(src, tmp_path / "out"))
    assert got["blob.dat"].status == "skipped"
    assert "binary" in got["blob.dat"].note


def test_batch_json_manifest_is_parseable(corpus, tmp_path):
    res = runner.invoke(
        app, ["batch", str(corpus), "--out", str(tmp_path / "o"), "--json", "--quiet"]
    )
    rows = [json.loads(line) for line in res.stdout.strip().splitlines()]
    assert {r["path"] for r in rows} == {
        "orders.json", os.path.join("sub", "page.html"), "mail.eml", "clean.txt"
    }
    for r in rows:
        assert r["status"] in {"compressed", "converted", "already_optimal", "skipped", "error"}
        assert set(r) >= {"path", "status", "category", "out",
                          "before_tokens", "after_tokens", "pct_saved", "note"}


def test_min_savings_marks_converted_vs_optimal(corpus, tmp_path):
    # With an impossible threshold, nothing is "compressed": format-changing
    # categories become "converted", the rest "already_optimal".
    got = _by_path(run_batch(corpus, tmp_path / "out", min_savings=99.0))
    assert got["orders.json"].status == "converted"  # .json -> .toon
    assert got[os.path.join("sub", "page.html")].status == "converted"  # .html -> .md
    assert got["clean.txt"].status == "already_optimal"
    assert (tmp_path / "out" / "orders.toon").exists()  # converted still writes


def test_copy_unchanged_mirrors_optimal_files(corpus, tmp_path):
    out = tmp_path / "out"
    run_batch(corpus, out, copy_unchanged=True)
    assert (out / "clean.txt").read_text() == "halo dunia"  # verbatim copy


def test_glob_filter(corpus, tmp_path):
    got = _by_path(run_batch(corpus, tmp_path / "out", glob=["*.json"]))
    assert set(got) == {"orders.json"}


def test_out_dir_inside_input_is_excluded(corpus, tmp_path):
    out = corpus / "out"  # output nested inside the input dir
    first = run_batch(corpus, out)
    second = run_batch(corpus, out)
    assert {o.path for o in first} == {o.path for o in second}
    assert not any(o.path.startswith("out") for o in second)


def test_workers_parallel_equals_serial(corpus, tmp_path):
    key = lambda o: (o.path, o.status, o.before_tokens, o.after_tokens)
    serial = [key(o) for o in run_batch(corpus, tmp_path / "o1", workers=1)]
    parallel = [key(o) for o in run_batch(corpus, tmp_path / "o2", workers=4)]
    assert serial == parallel


def test_gitignore_respected(corpus, tmp_path):
    subprocess.run(["git", "init", "-q", str(corpus)], check=True)
    (corpus / ".gitignore").write_text("ignored/\n")
    (corpus / "ignored").mkdir()
    (corpus / "ignored" / "secret.json").write_text('{"x":1}')
    got = _by_path(run_batch(corpus, tmp_path / "out"))
    assert not any("secret" in p for p in got)


def test_summary_line_counts(corpus, tmp_path):
    (corpus / "broken.json").write_text("{rusak")
    line = summarize(run_batch(corpus, tmp_path / "out"))
    assert "1 errors" in line
    assert "already optimal" in line


# --------------------------------------------------------------------------- #
# output naming
# --------------------------------------------------------------------------- #
def test_out_relpath_rules(tmp_path):
    from pathlib import Path

    assert str(out_relpath(Path("a/b.pdf"), "doc", "# md")) == os.path.join("a", "b.md")
    assert str(out_relpath(Path("x.json"), "data", "k[2]{a}:")) == "x.toon"
    assert str(out_relpath(Path("x.json"), "data", '{"a":1}')) == "x.json"  # JSON fallback
    assert str(out_relpath(Path("x.json"), "data", "a,b\n1,2")) == "x.csv"
    assert str(out_relpath(Path("m.eml"), "email", "t")) == "m.txt"
    assert str(out_relpath(Path("s.py"), "code", "pass")) == "s.py"  # code keeps name


def test_output_collision_is_disambiguated(tmp_path):
    """x.eml and x.srt must NOT silently overwrite each other's x.txt output."""
    src = tmp_path / "in"
    src.mkdir()
    (src / "x.eml").write_text(
        "From: a@x\nSubject: S\n\nIsi email cukup panjang untuk dikompres.\n"
        "> kutipan satu\n> kutipan dua panjang\n> kutipan tiga panjang sekali\n"
    )
    (src / "x.srt").write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nBudi: Isi, um, transkrip.\n\n"
        "2\n00:00:02,000 --> 00:00:03,000\nBudi: Lanjutan, uh, transkrip.\n"
    )
    out = tmp_path / "out"
    got = _by_path(run_batch(src, out))
    outs = {got["x.eml"].out, got["x.srt"].out}
    assert outs == {"x.eml.txt", "x.srt.txt"}  # appended-ext naming kicks in
    for name in outs:
        assert (out / name).exists()  # both outputs really exist
    # And the manifest never points two sources at one file.
    assert got["x.eml"].out != got["x.srt"].out


def test_no_collision_keeps_clean_names(tmp_path):
    """Disambiguation must NOT trigger for unique stems (normal case)."""
    src = tmp_path / "in"
    src.mkdir()
    (src / "orders.json").write_text(UNIFORM_JSON)
    got = _by_path(run_batch(src, tmp_path / "out"))
    assert got["orders.json"].out == "orders.toon"  # clean name preserved


def test_watch_collision_naming_stable_across_sweeps(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "x.srt").write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nBudi: Halo, um, semua orang di sini.\n"
    )
    out = tmp_path / "w"
    watch_sweep(src, out, settle_seconds=0)
    # A sibling stem appears later: the NEW file must use appended naming so it
    # can never clobber the existing x.txt from the earlier sweep.
    (src / "x.eml").write_text(
        "From: a@x\nSubject: S\n\nIsi baru.\n> kutip lama panjang sekali di sini\n"
    )
    changed = _by_path(watch_sweep(src, out, settle_seconds=0))
    assert changed["x.eml"].out in (None, "x.eml.txt")  # never plain x.txt
    if changed["x.eml"].out:
        assert (out / "x.eml.txt").exists()


# --------------------------------------------------------------------------- #
# watch
# --------------------------------------------------------------------------- #
def test_watch_first_sweep_processes_then_idempotent(corpus, tmp_path):
    out = tmp_path / "w"
    first = watch_sweep(corpus, out, settle_seconds=0)
    assert len(first) == 4
    assert (out / STATE_FILENAME).exists()
    second = watch_sweep(corpus, out, settle_seconds=0)
    assert second == []  # nothing changed -> nothing reprocessed


def test_watch_detects_new_and_modified_files(corpus, tmp_path):
    out = tmp_path / "w"
    watch_sweep(corpus, out, settle_seconds=0)

    (corpus / "new.json").write_text('{"rows":[{"a":1},{"a":2}]}')
    changed = watch_sweep(corpus, out, settle_seconds=0)
    assert [o.path for o in changed] == ["new.json"]

    # Modify an existing file (content longer -> size signature changes).
    (corpus / "clean.txt").write_text("halo dunia yang sudah berubah isinya")
    changed = watch_sweep(corpus, out, settle_seconds=0)
    assert [o.path for o in changed] == ["clean.txt"]


def test_watch_settle_window_skips_hot_files(corpus, tmp_path):
    # With a huge settle window every just-written file is "still being
    # written" and must be deferred to a later sweep, not processed.
    got = watch_sweep(corpus, tmp_path / "w", settle_seconds=3600)
    assert got == []


def test_watch_once_cli(corpus, tmp_path):
    out = tmp_path / "w"
    res = runner.invoke(app, ["watch", str(corpus), "--out", str(out),
                              "--once", "--settle", "0", "--json", "--quiet"])
    assert res.exit_code == 0
    rows = [json.loads(l) for l in res.stdout.strip().splitlines()]
    assert len(rows) == 4
    res2 = runner.invoke(app, ["watch", str(corpus), "--out", str(out),
                               "--once", "--settle", "0", "--json", "--quiet"])
    assert res2.stdout.strip() == ""  # idempotent second run


def test_watch_state_survives_corruption(corpus, tmp_path):
    out = tmp_path / "w"
    watch_sweep(corpus, out, settle_seconds=0)
    (out / STATE_FILENAME).write_text("{corrupt")  # damaged state
    redo = watch_sweep(corpus, out, settle_seconds=0)
    assert len(redo) == 4  # degrades to a full re-sweep, not a crash
