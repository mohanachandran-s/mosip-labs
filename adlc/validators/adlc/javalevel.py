"""The Java level of everything an upgraded module runs with (I175).

A jar built for Java 21 runs on Java 25, so a green build and smoke run say nothing when a library, a ref-impl or an
adapter was left behind. A jar a container downloads at start (`wget ... -O $loader_path/kernel-auth-adapter.jar`) is
not in the Maven tree either. This reads the class-file version of every jar the module resolves, packages or loads at
run time, and the Java version of its image.

  adlc upgrade deps --target 25 [--module api-test]     before the plan is approved, and again on the packaged jar
                                                        before COMMIT_PR; writes evidence/java-deps-<repo>.json

Leaving the plan and IMPLEMENTATION, a gap is a WARN: the plan is where it gets a version or a person's decision. At
COMMIT_PR it blocks. What cannot be read blocks at both.

  JLV-001  no inventory, or it does not cover the change, or its inputs changed since                 BLOCK
  JLV-002  a jar needs a newer Java than the image runs                                               WARN / BLOCK
  JLV-003  a jar of the organisation's own is below the target, and no person accepted it             WARN / BLOCK
  JLV-004  third-party jars below the target: normal, counted only                                    INFO
  JLV-005  a jar, the Maven tree or an image cannot be read                                           BLOCK (command: NOT_RUN)
  JLV-006  a jar loaded at run time is not declared in .adlc/module.yaml                              BLOCK
  JLV-007  the image runs a Java below the target                                                     WARN / BLOCK
  JLV-008  a build or test record ran on another JDK than the target                                  BLOCK
  JLV-009  an own jar was only installed on this machine: nobody else can resolve that version        WARN / BLOCK
  JLV-010  a checkout beside this one uses the module and is still on an older Java                    WARN

A module declares what the build cannot show, in .adlc/module.yaml:

  java:
    runtime_jars:                       # [] states there are none
      - {name: kernel-auth-adapter, artifact: "io.mosip.kernel:kernel-auth-adapter:1.3.0"}   # or path: lib/x.jar
    images: {"registry/base:stable": 25}                 # an image whose name does not say its Java version

A person accepts own jars below the target once, with a ticket: adlc limitation add --lim JLV-1 --ref <artifactId>
(repeat --ref) --text <why> --follow-up <key> --by <person>. Reads Maven modules only.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from .gitio import changed_files, git, show, top
from .result import BLOCK, INFO, WARN, Result

UPGRADES = ("dependency-upgrade", "dependency-upgrade-fast")
LEVEL_KEYS = {"java.version", "maven.compiler.release", "maven.compiler.source", "maven.compiler.target"}
NESTED = re.compile(r"^(BOOT-INF/lib|WEB-INF/lib|lib)/[^/]+\.jar$")
NOT_SHIPPED = re.compile(r"(-sources|-javadoc|-tests|-test-sources)\.jar$|^original-")
ANSI = re.compile(r"\x1b\[[0-9;]*m")
DOCKERFILE = re.compile(r"(?i)^(dockerfile[\w.-]*|[\w-]+\.dockerfile)$")
JAR = re.compile(r"[\w.-]+\.jar\b")
MAVEN = re.compile(r"\b(mvnw?|gradlew?)\b")


# --- reading levels --------------------------------------------------------------------------------------------------
def _number(text: str) -> int | None:
    m = re.match(r"\s*(?:1\.)?(\d+)", text or "")
    return int(m.group(1)) if m else None


def _class_level(head: bytes) -> int | None:
    return int.from_bytes(head[6:8], "big") - 44 if len(head) == 8 and head[:4] == b"\xca\xfe\xba\xbe" else None


def read_jar(source: str | Path | bytes) -> dict:
    """{"level": the newest class in it (None without classes), "group", "artifact", "nested": {name: bytes}}.
    Classes for a newer Java under META-INF/versions, and module-info, are loaded only by a Java that knows them."""
    out: dict = {"level": None, "group": "", "artifact": "", "nested": {}}
    poms = []
    with zipfile.ZipFile(io.BytesIO(source) if isinstance(source, bytes) else source) as z:
        for name in z.namelist():
            if name.endswith(".class"):
                if "META-INF/versions/" in name or name.endswith("module-info.class"):
                    continue
                with z.open(name) as f:
                    level = _class_level(f.read(8))
                if level is None:
                    raise ValueError(f"{name} is not a class file")
                out["level"] = max(level, out["level"] or 0)
            elif NESTED.match(name):
                out["nested"][name.rsplit("/", 1)[-1]] = z.read(name)
            elif name.startswith("META-INF/maven/") and name.endswith("/pom.properties"):
                poms.append(name.split("/"))
        if len(poms) == 1 and len(poms[0]) == 5:                   # several: a shaded jar, whose own one is unknown
            out["group"], out["artifact"] = poms[0][2], poms[0][3]
    return out


def image_level(ref: str) -> int | None:
    """The Java version an image name states: eclipse-temurin:21-jre-alpine, mosipid/openjdk-21-jre:21.0.4."""
    name, _, tag = ref.split("@", 1)[0].rpartition(":")
    if not name or "/" in tag:
        name, tag = ref, ""
    last = name.rsplit("/", 1)[-1]
    java = r"(?i)(?:jdk|jre|java|temurin|corretto|zulu|liberica|semeru)"
    named = re.search(java, last)                                  # else the tag's first number is another tool's version
    for text, rx in ((tag, java + r"-?(\d+)"), (tag if named else "", r"^(?:1\.)?(\d+)(?!\d)"),
                     (last if named else "", r"(?:^|\D)(\d+)(?:\D|$)")):
        m = re.search(rx, text)
        if m:
            return int(m.group(1))
    return None


def final_image(text: str) -> str:
    """The image the last stage of a Dockerfile runs on, with earlier stages and ARG defaults resolved."""
    args = dict(re.findall(r"(?mi)^\s*ARG\s+(\w+)=[\"']?([^\s\"']+)", text))
    stages: dict[str, str] = {}
    ref = ""
    for m in re.finditer(r"(?mi)^\s*FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?", text):
        ref = re.sub(r"\$\{?(\w+)(?::-[^}]*)?\}?", lambda a: args.get(a.group(1), a.group(0)), m.group(1))
        ref = stages.get(ref.lower(), ref)
        if m.group(2):
            stages[m.group(2).lower()] = ref
    return ref


def runtime_downloads(text: str) -> tuple[set[str], list[str], bool]:
    """(jars a script downloads, sources copied into the loader path, whether it sets a loader path)."""
    text = re.sub(r"(?m)^\s*#.*$", "", text)
    text = re.sub(r"\\\r?\n", " ", text)
    names, copied = set(), []
    for command in re.split(r";|&&|\|\||\n", text):
        if re.search(r"\b(wget|curl)\b", command) or re.match(r"(?i)\s*ADD\s+(?:--\S+\s+)*[\"']?https?:", command):
            found = JAR.findall(command)
            if found:
                names.add(found[-1])                               # the -O name comes after the URL
            elif re.search(r"loader_?path", command, re.I):
                names.add("a download into the loader path")
        elif re.match(r"(?i)\s*(ADD|COPY)\s", command) and re.search(r"loader_?path", command, re.I):
            copied += [w for w in command.split()[1:-1] if not w.startswith("--")]
    return names, copied, bool(re.search(r"loader[._]path", text, re.I))


def pom_levels(text: str) -> dict[str, int]:
    """The Java levels a pom states: its properties and the compiler plugin's own configuration."""
    from .upgrade import _child, _parse, _properties, _tag, _value
    root = _parse(text or "")
    if root is None:
        return {}
    out = {k: _number(v[-1]) for k, v in _properties(root).items() if k in LEVEL_KEYS and v}
    for plugin in (e for e in root.iter() if _tag(e) == "plugin"
                   and _value(_child(e, "artifactId")) == "maven-compiler-plugin"):
        for el in plugin.iter():
            if _tag(el) in ("release", "source", "target"):
                out["compiler." + _tag(el)] = _number(_value(el))
    return {k: v for k, v in out.items() if v}


# --- one repository --------------------------------------------------------------------------------------------------
def _tracked(root: Path) -> list[str]:
    return git(root, "ls-files", "--cached", "--others", "--exclude-standard").splitlines()


def _inside(path: str, modules: list[str]) -> bool:
    return any(m in ("", ".") or path == m or path.startswith(m.rstrip("/") + "/") for m in modules)


def _dir(path: str) -> str:
    return path.rpartition("/")[0]


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _config(root: Path, doc: dict) -> dict:
    import yaml

    from . import workspace
    ctx = workspace.context_dir(root, doc)
    try:
        data = yaml.safe_load(_text(ctx / "module.yaml")) if ctx else {}
    except yaml.YAMLError:
        data = {}
    java = data.get("java") if isinstance(data, dict) else {}
    return java if isinstance(java, dict) else {}


def _own_groups(config: dict) -> list[str]:
    from . import pack
    try:
        found = pack.load().get("own_groups") or []
    except FileNotFoundError:
        found = []
    return [str(g) for g in [*found, *(config.get("own_groups") or [])]]


def _m2() -> Path:
    home = Path.home() / ".m2"
    m = re.search(r"<localRepository>\s*([^<$]+?)\s*</localRepository>", _text(home / "settings.xml"))
    return Path(m.group(1)) if m else home / "repository"


def published(jar: Path) -> bool | None:
    """False when Maven's own note says the jar was only installed here; None when there is no note."""
    note = _text(jar.parent / "_remote.repositories")
    origins = [ln.split(">", 1)[1].rstrip("= \t") for ln in note.splitlines() if ln.startswith(jar.name + ">")]
    return any(origins) if origins else None


def parse_list(text: str) -> list[tuple[str, str, str, str]]:
    """(group, artifact, version, file) from `mvn dependency:list -DoutputAbsoluteArtifactFilename=true`."""
    out = []
    for line in ANSI.sub("", text).splitlines():
        m = re.match(r"^\s*(\S+?):(?:compile|runtime|system|provided)(?:\s*\(optional\)?\s*\)?)?:(.+?)(?:\s+--\s+module.*)?\s*$", line)
        parts = m.group(1).split(":") if m else []
        if len(parts) >= 4 and parts[2] != "pom":                  # a pom dependency only groups others
            out.append((parts[0], parts[1], parts[-1], m.group(2).strip()))
    return out


def maven_jars(root: Path, module: str) -> tuple[list[tuple[str, str, str, str]], str]:
    """Every run-time dependency Maven resolves for a module, or why it cannot. Sibling modules resolve only when the
    same run compiles them, so a plain listing that fails is tried once more with `compile`."""
    from .clip import child_env, resolve_argv
    from .evidence import _with_module_env
    pom = root / module / "pom.xml"
    env = child_env(_with_module_env(str(root), []))
    why = ""
    for goals in (["dependency:list"], ["compile", "dependency:list"]):
        with tempfile.TemporaryDirectory(prefix="adlc-java-") as tmp:
            out = Path(tmp) / "deps.txt"
            command = ["mvn", "-B", "-f", str(pom), *goals, "-DincludeScope=runtime", "-DoutputAbsoluteArtifactFilename=true",
                       f"-DoutputFile={out}", "-DappendOutput=true", "-Dgpg.skip=true", "-Dmaven.gitcommitid.skip=true"]
            try:
                p = subprocess.run(resolve_argv(command, env), capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", env=env, cwd=str(root), timeout=1200)
            except (OSError, subprocess.TimeoutExpired) as e:
                return [], f"mvn dependency:list did not run: {e}"
            if p.returncode == 0 and out.is_file():
                return parse_list(_text(out)), ""
            errors = [ln for ln in (p.stdout or "").splitlines() if ln.startswith("[ERROR]")]
            why = (errors or [f"exit {p.returncode}, no list written"])[0][:300]
    return [], f"mvn dependency:list failed: {why}"


def inputs_digest(root: Path, modules: list[str], config: dict) -> str:
    """The files that decide the inventory. A jar path or level in none of them cannot have moved."""
    h = hashlib.sha256(json.dumps(config, sort_keys=True, default=str).encode("utf-8"))
    for path in sorted(_tracked(root)):
        name = path.rsplit("/", 1)[-1]
        if name == "pom.xml" or _inside(path, modules) and (DOCKERFILE.match(name) or name.endswith(".sh")):
            try:
                body = (root / path).read_bytes().replace(b"\r\n", b"\n")
            except OSError:
                continue
            h.update(path.encode("utf-8") + b"\0" + hashlib.sha256(body).digest())
    return h.hexdigest()


def inventory(root: Path, modules: list[str], target: int, doc: dict, before: dict | None = None) -> dict:
    config = _config(root, doc)
    groups = _own_groups(config)
    jars: list[dict] = []
    problems: list[str] = []
    undeclared: list[str] = []
    seen: set[str] = set()

    # a jar read for the plan and unchanged since is not opened again: hundreds of them take a minute
    kept = {j["file"]: j for j in (before or {}).get("jars") or [] if j.get("file")}

    def add(source: str, name: str, file: Path | bytes, group="", artifact="", version="", where="") -> dict | None:
        try:
            if isinstance(file, Path) and not file.is_file():
                raise FileNotFoundError("the file is missing")
            stamp = f"{file}|{file.stat().st_size}|{file.stat().st_mtime_ns}" if isinstance(file, Path) else ""
            facts = {**kept[stamp], "nested": {}} if source == "maven" and stamp in kept else read_jar(file)
        except (OSError, ValueError, zipfile.BadZipFile, NotImplementedError, RuntimeError) as e:
            problems.append(f"{name} ({source}): {str(e) or type(e).__name__}")
            return None
        group, artifact = group or facts["group"], artifact or facts["artifact"] or name.removesuffix(".jar")
        own = source == "packaged" or any(group == g or group.startswith(g + ".") for g in groups)
        jars.append({"name": name, "source": source, "group": group, "artifact": artifact, "version": version,
                     "level": facts["level"], "own": own, "where": where, "file": stamp,
                     "published": published(file) if own and source in ("maven", "runtime") and isinstance(file, Path) else None})
        return facts

    tracked = [p for p in _tracked(root) if _inside(p, modules)]
    poms = [p for p in tracked if p.rsplit("/", 1)[-1] == "pom.xml"]
    for module in modules:
        if not (root / module / "pom.xml").is_file():
            problems.append(f"{module}: no pom.xml (only Maven modules can be read)")
            continue
        rows, why = maven_jars(root, module)
        if why:
            problems.append(f"{module}: {why}")
        for group, artifact, version, file in rows:
            path = Path(file)
            if path.is_dir() or root in path.parents and "target" in path.parts:
                continue                                           # a module of this build: read from its package below
            if path.name not in seen:
                seen.add(path.name)
                add("maven", path.name, path, group, artifact, version)

    for pom in poms:
        for jar in sorted((root / _dir(pom) / "target").glob("*.jar")):
            if NOT_SHIPPED.search(jar.name):
                continue
            facts = add("packaged", jar.name, jar, where=jar.relative_to(root).as_posix())
            for name, body in (facts or {}).get("nested", {}).items():
                if name not in seen:
                    seen.add(name)
                    add("bundled", name, body, where=jar.name)

    declared = config.get("runtime_jars")
    rows = [r for r in declared if isinstance(r, dict) and r.get("name")] if isinstance(declared, list) else []
    known = {str(r["name"]).removesuffix(".jar") for r in rows}
    images: dict[str, int | None] = {}
    stated = config.get("images") if isinstance(config.get("images"), dict) else {}
    for path in tracked:
        name = path.rsplit("/", 1)[-1]
        docker = bool(DOCKERFILE.match(name))
        if not docker and not name.endswith(".sh"):
            continue
        text = _text(root / path)
        wanted, copied, loads = runtime_downloads(text)
        for pattern in copied:
            found = [f for f in sorted((root / _dir(path)).glob(pattern.strip("\"'").removeprefix("./"))) if f.suffix == ".jar"] \
                if not pattern.strip("\"'").startswith(("/", "$")) else []
            for file in found:
                add("runtime", file.name, file, where=path)
            if not found:
                wanted.add(pattern.strip("\"'").rsplit("/", 1)[-1] if pattern.endswith(".jar") else pattern)
        missing = sorted(n for n in wanted if n.removesuffix(".jar") not in known)
        undeclared += [f"{n} ({path})" for n in missing]
        if loads and not wanted and not copied and declared is None:
            undeclared.append(f"the loader path ({path})")
        if docker and re.search(r"\bjava\b|\.jar\b", text):
            ref = final_image(text)
            images[ref] = _number(str(stated[ref])) if ref in stated else image_level(ref)
    for row in rows:
        name = str(row["name"]).removesuffix(".jar") + ".jar"
        parts = str(row.get("artifact") or "").split(":")
        if row.get("path"):
            add("runtime", name, root / str(row["path"]), where=".adlc/module.yaml")
        elif len(parts) in (3, 4) and all(parts):
            group, artifact, version = parts[:3]
            file = _m2().joinpath(*group.split("."), artifact, version,
                                  f"{artifact}-{version}{'-' + parts[3] if len(parts) == 4 else ''}.jar")
            if not file.is_file():
                problems.append(f"{name}: not in the local Maven repository; run mvn dependency:get -Dartifact={row['artifact']}"
                                if len(parts) == 3 else f"{name}: {file} is missing")
            else:
                add("runtime", name, file, group, artifact, version, where=".adlc/module.yaml")
        else:
            problems.append(f"{name}: .adlc/module.yaml names neither path nor artifact group:artifact:version")
    problems += [f"image {ref}: its name does not state a Java version (declare java.images in .adlc/module.yaml)"
                 for ref, level in images.items() if not level]
    return {"target": target, "modules": modules, "images": images, "jars": jars, "problems": problems,
            "undeclared": sorted(set(undeclared)), "consumers": consumers(root, poms, target),
            "inputs": inputs_digest(root, modules, config), "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


def consumers(root: Path, poms: list[str], target: int) -> list[str]:
    """Checkouts beside this one that depend on the module and state an older Java, as their files are now."""
    from . import workspace
    from .upgrade import _child, _parse, _tag, _value
    mine = set()
    for pom in poms:
        tree = _parse(_text(root / pom))
        if tree is not None:
            mine.add(_value(_child(tree, "artifactId")))
    mine.discard("")
    clone = workspace.main_clone(root) or root
    out = []
    for other in sorted(clone.parent.iterdir()) if mine else []:
        if other == clone or not (other / ".git").exists():
            continue
        try:
            names = [n for n in git(other, "ls-files").splitlines() if n.rsplit("/", 1)[-1] == "pom.xml"]
        except RuntimeError:
            continue
        uses: set[str] = set()
        levels: list[int] = []
        for name in names:
            text = _text(other / name)
            levels += pom_levels(text).values()
            tree = _parse(text) if any(a in text for a in mine) else None
            if tree is not None:
                uses |= mine & {_value(_child(d, "artifactId")) for d in tree.iter() if _tag(d) == "dependency"}
        if uses and levels and min(levels) < target:
            out.append(f"{other.name} (Java {min(levels)}, uses {', '.join(sorted(uses)[:3])})")
    return out


# --- rules -----------------------------------------------------------------------------------------------------------
def _accepted(doc: dict, artifact: str) -> bool:
    from .records import _is_agent
    return any(str(k.get("id")).startswith("JLV") and artifact in (k.get("refs") or []) and k.get("follow_up") and k.get("accepted_by")
               and not _is_agent(k["accepted_by"]) for k in doc.get("known_limitations") or [])


def _some(items: list[str], n: int = 6) -> str:
    return ", ".join(items[:n]) + (f" and {len(items) - n} more" if len(items) > n else "")


def _label(jar: dict) -> str:
    version = f":{jar['version']}" if jar.get("version") else ""
    return f"{jar['artifact']}{version} (Java {jar['level']}, {jar['source']})"


def judge(rec: dict, doc: dict, res: Result, final: bool) -> None:
    gap = BLOCK if final else WARN
    target, jars = rec["target"], rec["jars"]
    levels = [v for v in rec["images"].values() if v]
    runtime = min(levels) if levels else target
    for problem in rec["problems"]:
        res.add("JLV-005", BLOCK, f"cannot be read, so its Java level is unknown: {problem}")
    if rec["undeclared"]:
        res.add("JLV-006", BLOCK, f"loaded at run time and not declared: {_some(rec['undeclared'])}",
                remediation="list each under java.runtime_jars in .adlc/module.yaml with its artifact or path "
                            "(runtime_jars: [] states there are none)")
    if runtime < target:
        old = [f"{ref} (Java {v})" for ref, v in rec["images"].items() if v and v < target]
        res.add("JLV-007", gap, f"the image is below Java {target}: {_some(old)}", remediation="move the base image in this change")
    newer = [_label(j) for j in jars if (j["level"] or 0) > runtime]
    if newer:
        res.add("JLV-002", gap, f"needs a newer Java than the Java {runtime} it runs on: {_some(newer)}",
                remediation="it would stop with UnsupportedClassVersionError: move the image, or use a version built for it")
    behind = [j for j in jars if j["own"] and j["level"] and j["level"] < target]
    left = [j for j in behind if not _accepted(doc, j["artifact"])]
    if left:
        res.add("JLV-003", gap, f"own jars still built for an older Java than {target}: {_some([_label(j) for j in left], 12)}",
                remediation="migrate and publish each first and use that version (rebuild a packaged one: mvn clean package), "
                            "or a person accepts them once: adlc limitation add --lim JLV-1 "
                            + " ".join(f"--ref {a}" for a in sorted({j["artifact"] for j in left}))
                            + " --text <why> --follow-up <key> --by <person>")
    if len(behind) > len(left):
        res.add("JLV-003", INFO, f"accepted below Java {target}: {_some([_label(j) for j in behind if j not in left])}")
    local = [_label(j) for j in jars if j.get("published") is False]
    if local:
        res.add("JLV-009", gap, f"only installed on this machine, not published: {_some(local)}",
                remediation="publish that version first; CI and the other modules cannot resolve it")
    third = sum(1 for j in jars if not j["own"] and j["level"] and j["level"] < target)
    res.add("JLV-004", INFO, f"{len(jars)} jars read; {third} third-party ones are built for an older Java, which is normal")
    if rec["consumers"]:
        res.add("JLV-010", WARN, f"still on an older Java and using this module: {_some(rec['consumers'])}",
                remediation=f"a jar built for Java {target} does not load there: agree the order before publishing it")


def level_changes(root: Path, base: str) -> dict[str, int]:
    """{path: the new Java level} for every pom or Dockerfile whose level this change moves."""
    out = {}
    for path, status in changed_files(root, base).items():
        name = path.rsplit("/", 1)[-1]
        if status == "D":
            continue
        old, new = show(root, base, path) or "", _text(root / path)
        if name == "pom.xml":
            before, after = pom_levels(old), pom_levels(new)
            moved = [v for k, v in after.items() if before.get(k) != v]
            if moved and old:
                out[path] = max(moved)
        elif DOCKERFILE.match(name) and old:
            a, b = image_level(final_image(old)), image_level(final_image(new))
            if b and a != b:
                out[path] = b
    return out


def _file(manifest_path: str, name: str) -> Path:
    return Path(manifest_path).resolve().parent / "evidence" / f"java-deps-{re.sub(r'[^A-Za-z0-9_.-]', '_', name)}.json"


def _target(doc: dict) -> int:
    return int((doc.get("upgrade") or {}).get("java_target") or 0)


def check(manifest_path: str, doc: dict, res: Result, final: bool) -> int:
    """Judge the recorded inventory of every changed repository. Returns the target (0: no Java level change)."""
    from .manifest import _repo_base, changed_repos
    target = _target(doc)
    fix = "adlc upgrade deps --target <Java version> --module <dir> (--module . for the whole repository)"
    for entry in changed_repos(doc):
        path, base, name = entry.get("path") or "", _repo_base(doc, entry), entry.get("name") or "repo"
        if not path or not Path(path).is_dir() or not base:
            if target:
                res.add("JLV-001", BLOCK, f"{name}: no checkout path or base commit on the task")
            continue
        root = top(path)
        try:
            moved = level_changes(root, base)
        except (RuntimeError, OSError) as e:
            res.add("JLV-001", BLOCK, f"{name}: the change cannot be read: {e}")
            continue
        if not target and not moved:
            continue
        try:
            rec = json.loads(_file(manifest_path, name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rec = None
        if not target or rec is None:
            if moved or target:
                what = f" and {_some(sorted(moved))} changes the Java level" if moved else ""
                res.add("JLV-001", BLOCK, f"{name}: no inventory of the jars' Java levels{what}", remediation=fix)
            continue
        wrong = sorted(f"{p} (Java {v})" for p, v in moved.items() if v != target)
        outside = sorted(p for p in moved if not _inside(p, rec["modules"]))
        if rec["target"] != target or wrong:
            res.add("JLV-001", BLOCK, f"{name}: the inventory is for Java {rec['target']}, the change is not: {_some(wrong) or target}",
                    remediation=fix)
        if outside:
            res.add("JLV-001", BLOCK, f"{name}: the inventory does not cover {_some(outside)}", remediation=fix)
        if final and rec["inputs"] != inputs_digest(root, rec["modules"], _config(root, doc)):
            res.add("JLV-001", BLOCK, f"{name}: a pom, Dockerfile, script or declaration changed since the inventory",
                    remediation="package the module, then " + fix)
        elif final and not any(j["source"] == "packaged" for j in rec["jars"]):
            res.add("JLV-001", BLOCK, f"{name}: the inventory has no packaged jar",
                    remediation="mvn clean package on the target JDK, then " + fix)
        judge(rec, doc, res, final)
    return target


def check_jdk(manifest_path: str, target: int, res: Result) -> None:
    """The runs the build and test gates read must have used the target JDK. A baseline run may use the old one."""
    from . import gates
    folder = Path(manifest_path).resolve().parent / "evidence"
    for gate in ("build", "unit_tests", "component_tests"):
        found = []
        for path in sorted(folder.glob("*.json")):
            try:
                rec = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(rec, dict) and not path.name.endswith(".rerun.json") and gates._record_matches(gate, path, rec):
                found.append(path)
        for path in gates._newest_per_repo(found)[0] if found else []:
            rec = json.loads(path.read_text(encoding="utf-8"))
            said = str(rec.get("java_version") or "")
            m = re.search(r"\"(?:1\.)?(\d+)|(?:openjdk|java)\s+(?:1\.)?(\d+)", said)
            used = int(m.group(1) or m.group(2)) if m else None
            if used != target and (used or MAVEN.search(str(rec.get("command") or ""))):
                res.add("JLV-008", BLOCK, f"{path.name} ran on {f'Java {used}' if used else 'an unknown JDK'}, not Java {target}",
                        path=str(path), remediation="adlc run --env JAVA_HOME=<JDK of the target> ... (or build.java_home in "
                                                    ".adlc/module.yaml), and record it again")


def check_order(manifest_path: str, res: Result) -> None:
    """Every hard dependency is on its base branch (HD-001/002), read now rather than from a stamp that can go stale."""
    from . import integration
    one = integration.dependencies(manifest_path)
    res.findings += [f for f in one.findings if f.severity == BLOCK]
    if one.status == "NOT_RUN":
        res.add("HD-002", BLOCK, f"a hard dependency cannot be checked: {one.summary}")


def enforce(manifest_path: str, src: str | None, to_state: str, doc: dict, res: Result) -> None:
    from . import proportion
    if (doc.get("task_type") or "") not in UPGRADES or not proportion.applies(doc):
        return
    final = to_state == "COMMIT_PR"
    if final or src == "IMPLEMENTATION_PLAN" or src == "IMPLEMENTATION" and to_state == "DETERMINISTIC_VALIDATION":
        check(manifest_path, doc, res, final)
    if final or src == "REPO_READY" and to_state == "IMPLEMENTATION":
        check_order(manifest_path, res)
    if _target(doc) and (final or to_state == "IMPLEMENTATION_REVIEW"):
        check_jdk(manifest_path, _target(doc), res)


def record(path: str, target: int, modules: list[str]) -> Result:
    """adlc upgrade deps: write the inventory of every changed repository and the target on the task."""
    from .manifest import changed_repos
    from .records import _load, _save
    res = Result("upgrade-deps", inputs={"manifest": path, "target": target})
    doc = _load(path)
    if (doc.get("task_type") or "") not in UPGRADES:
        res.add("UPG-006", BLOCK, f"{doc.get('task_id')} is a {doc.get('task_type')} task, not a dependency upgrade")
        return res.finish()
    if not target or target < 8:
        res.add("UPG-006", BLOCK, "--target names the Java version the module moves to, e.g. 25")
        return res.finish()
    modules = [m.replace("\\", "/").strip("/").removeprefix("./") or "." for m in modules or ["."]]
    repos = [r for r in changed_repos(doc) if r.get("path") and Path(r["path"]).is_dir()]
    if not repos:
        res.add("UPG-002", BLOCK, "no checkout path on the task")
        return res.finish()
    unread = False
    for entry in repos:
        out = _file(path, entry.get("name") or "repo")
        try:
            before = json.loads(out.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            before = None
        rec = inventory(top(entry["path"]), modules, target, doc, before)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
        judge(rec, doc, res, final=False)
        unread = unread or bool(rec["problems"])
    doc.setdefault("upgrade", {})["java_target"] = target
    saved = _save(path, doc, Result("upgrade-deps"), f"Java {target} inventory recorded")
    res.findings += [f for f in saved.findings if f.severity == BLOCK]
    res.finish()
    if unread:
        res.status = "NOT_RUN"                                     # an unread jar is never a pass
    return res
