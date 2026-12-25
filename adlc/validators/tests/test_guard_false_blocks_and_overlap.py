"""B238/B239: guard false blocks on shell calls; I194: two open tasks on the same ticket and base."""
import json
from pathlib import Path

from adlc import guard, task
from test_sdlc import doc  # noqa: F401


def test_a_sed_on_another_file_beside_an_adlc_manifest_command_is_not_a_manifest_edit():
    ok = ("cd /d/x; T=.adlc-work/tasks/X; sed -i '1s/.*/# H/' $T/packets/HANDOFF.md\n"
          "adlc manifest $T/task-manifest.json --to DESIGN --apply 2>&1 | tail -2")
    assert guard.classify_shell(ok) != "deny_manifest"
    for bad in ("M=.adlc-work/tasks/X/task-manifest.json\nsed -i 's/a/b/' $M",          # the real edits still block
                "echo hi\nsed -i 's/a/b/' .adlc-work/tasks/X/task-manifest.json",
                "M=.adlc-work/tasks/X/task-manifest.json\necho '{}' > $M",
                "python - <<E\nimport json\nopen('.adlc-work/tasks/X/task-manifest.json','w').write('{}')\nE"):
        assert guard.classify_shell(bad) == "deny_manifest", bad


def test_adlc_bin_on_path_is_not_a_write_into_adlc():
    root = guard.adlc_roots()[0].as_posix()
    r = "/" + root[0].lower() + root[2:] if root[1] == ":" else root
    ok = (f'export PATH="{r}/bin:$PATH"; cd /d/x/packets\n'
          "python - <<E\ns=open('DESIGN.md',encoding='utf-8').read()\nopen('DESIGN.md','w',encoding='utf-8').write(s)\nE")
    assert guard._shell_writes_adlc(ok) == ""
    bad = f'export PATH="{r}/bin:$PATH"\npython - <<E\nopen("{r}/validators/adlc/guard.py","w").write("x")\nE'
    assert guard._shell_writes_adlc(bad)                                                  # a real write still blocks


def _task(root: Path, tid: str, key: str, base: str, paths: list[str], state: str = "DESIGN") -> Path:
    d = doc(scope={"module": "svc", "approved_paths": paths,
                   "repositories": [{"name": "svc", "path": "x", "role": "primary", "baseline_commit": base}]},
            current_state=state)
    d.update(task_id=tid, tracker={"key": key})
    p = root / tid / "task-manifest.json"
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps(d), encoding="utf-8")
    return p


def test_open_tasks_on_the_same_ticket_and_base_are_named(tmp_path):
    a = _task(tmp_path, "A", "#1384", "27947c6f5d", ["admin/src/main/java/hotlist/"])
    _task(tmp_path, "B", "#1384", "27947c6f5d", ["admin/src/main/java/hotlist/Config.java"])
    _task(tmp_path, "C", "#1384", "27947c6f5d", ["docs/other/"])                 # same ticket, no shared path
    _task(tmp_path, "D", "#9999", "aaaaaaaaaa", ["admin/src/main/java/hotlist/"])  # nothing shared
    _task(tmp_path, "E", "#1384", "27947c6f5d", ["admin/"], state="DONE")          # finished
    for i, scope in enumerate(({"repositories": ["svc"]}, {"repositories": None}, ["svc"], {"approved_paths": [1]})):
        broken = _task(tmp_path, f"BROKEN{i}", "#1384", "27947c6f5d", [])      # a badly written task beside this one
        broken.write_text(json.dumps({"task_id": f"BROKEN{i}", "tracker": {"key": "#1384"}, "scope": scope}),
                          encoding="utf-8")
    lines = task.overlapping_tasks(json.loads(a.read_text(encoding="utf-8")), a)
    assert len(lines) == 1 and lines[0].startswith("B (DESIGN)") and "ticket #1384" in lines[0], lines
