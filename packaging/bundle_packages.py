"""Works out which installed Python packages the program needs, and copies them into the packaged runtime.

The starting point is the program's requirements.txt. Each requirement is looked up among the packages installed in
the Python that runs the build, together with everything those packages need in turn. Nothing is downloaded: a
package that is not installed is either a build error or, when the program can run without it, left out with a note.

Only the standard library is used, so the build has no requirements of its own. That is why this file reads
requirement lines, version rules and environment markers itself instead of using the "packaging" library.
"""
import importlib.metadata
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import sys


class BuildProblem(Exception):
    """Something the person running the build has to fix. The message is written for them."""


class Unusable(Exception):
    """One requirement cannot be bundled from this computer: it is not installed, or the wrong version is."""


def normalize(name):
    """The form of a package name that PyPI treats as equal: lowercase, with runs of - _ . as one dash."""
    return re.sub(r"[-_.]+", "-", name).lower()


# ---------------------------------------------------------------------------------------------------------------
# Version numbers and version rules (PEP 440)
# ---------------------------------------------------------------------------------------------------------------

_VERSION = re.compile(r"""
    ^\s*v?
    (?:(?P<epoch>[0-9]+)!)?
    (?P<release>[0-9]+(?:\.[0-9]+)*)
    (?:[-_.]?(?P<pre_l>alpha|a|beta|b|preview|pre|c|rc)[-_.]?(?P<pre_n>[0-9]+)?)?
    (?P<post>-(?P<post_n1>[0-9]+)|[-_.]?(?:post|rev|r)[-_.]?(?P<post_n2>[0-9]+)?)?
    (?P<dev>[-_.]?dev[-_.]?(?P<dev_n>[0-9]+)?)?
    (?:\+(?P<local>[a-z0-9]+(?:[-_.][a-z0-9]+)*))?
    \s*$""", re.VERBOSE | re.IGNORECASE)
_PRE_LETTERS = {"alpha": "a", "a": "a", "beta": "b", "b": "b", "c": "rc", "rc": "rc", "pre": "rc", "preview": "rc"}


class Version:
    """A version number that sorts the way pip sorts it."""

    def __init__(self, text):
        match = _VERSION.match(text)
        if not match:
            raise ValueError(f"{text!r} is not a version number")
        self.text = text.strip()
        self.epoch = int(match["epoch"] or 0)
        self.release = tuple(int(part) for part in match["release"].split("."))
        self.pre = (_PRE_LETTERS[match["pre_l"].lower()], int(match["pre_n"] or 0)) if match["pre_l"] else None
        self.post = int(match["post_n1"] or match["post_n2"] or 0) if match["post"] else None
        self.dev = int(match["dev_n"] or 0) if match["dev"] else None
        self.local = None
        if match["local"]:
            self.local = tuple(int(part) if part.isdigit() else part.lower() for part in re.split(r"[-_.]", match["local"]))

    def key(self, local=True):
        """A tuple that orders versions: 1.0.dev1 < 1.0a1 < 1.0 < 1.0.post1, and 1.0 equals 1.0.0."""
        release = list(self.release)
        while len(release) > 1 and release[-1] == 0:
            release.pop()
        if self.pre is not None:
            pre = (0, self.pre[0], self.pre[1])
        elif self.post is None and self.dev is not None:
            pre = (-1,)                          # a bare development release comes before any pre-release
        else:
            pre = (1,)
        post = (-1,) if self.post is None else (0, self.post)
        dev = (1,) if self.dev is None else (0, self.dev)
        if self.local is None or not local:
            suffix = (-1,)
        else:
            suffix = (0, tuple((1, part) if isinstance(part, int) else (0, part) for part in self.local))
        return (self.epoch, tuple(release), pre, post, dev, suffix)

    def base(self):
        """The same version without pre-release, post-release, development and local parts."""
        release = list(self.release)
        while len(release) > 1 and release[-1] == 0:
            release.pop()
        return (self.epoch, tuple(release))


_CLAUSE = re.compile(r"^\s*(===|~=|==|!=|<=|>=|<|>)\s*(\S+)\s*$")


def _clause_holds(found, operator, wanted):
    if operator == "===":
        return found.text.lower() == wanted.lower()
    if wanted.endswith(".*"):
        if operator not in ("==", "!="):
            raise ValueError(f"A trailing .* is only allowed with == and !=, not in {operator}{wanted}")
        prefix = Version(wanted[:-2])
        if prefix.pre or prefix.post is not None or prefix.dev is not None or prefix.local:
            raise ValueError(f"The rule {operator}{wanted} is more detailed than this build understands")
        padded = found.release + (0,) * (len(prefix.release) - len(found.release))
        same = found.epoch == prefix.epoch and padded[:len(prefix.release)] == prefix.release
        return same if operator == "==" else not same
    rule = Version(wanted)
    if operator in ("==", "!="):
        same = found.key(local=rule.local is not None) == rule.key()
        return same if operator == "==" else not same
    if operator == "<=":
        return found.key(local=False) <= rule.key(local=False)
    if operator == ">=":
        return found.key(local=False) >= rule.key(local=False)
    if operator == "<":
        if not found.key() < rule.key():
            return False
        # "<2.0" does not let in a pre-release of 2.0 itself.
        early = found.pre is not None or found.dev is not None
        return not (early and rule.pre is None and rule.dev is None and found.base() == rule.base())
    if operator == ">":
        if not found.key() > rule.key():
            return False
        # ">1.7" does not let in 1.7.post1 or 1.7+local.
        if found.post is not None and rule.post is None and found.base() == rule.base():
            return False
        return not (found.local is not None and found.base() == rule.base())
    # "~=2.2" means at least 2.2 and still in the 2.x series.
    kept = rule.release[:-1]
    if not kept:
        raise ValueError(f"The rule ~={wanted} needs at least two numbers, such as ~=2.2")
    padded = found.release + (0,) * (len(kept) - len(found.release))
    return found.key(local=False) >= rule.key(local=False) and found.epoch == rule.epoch and padded[:len(kept)] == kept


def satisfies(version, rules):
    """Whether an installed version meets a comma-separated rule such as ">=1.27,<2". An empty rule accepts all."""
    found = Version(version)
    for clause in filter(None, (part.strip() for part in rules.split(","))):
        match = _CLAUSE.match(clause)
        if not match:
            raise ValueError(f"{clause!r} is not a version rule")
        if not _clause_holds(found, match[1], match[2]):
            return False
    return True


# ---------------------------------------------------------------------------------------------------------------
# Environment markers (PEP 508), such as: sys_platform == "win32" and python_version >= "3.10"
# ---------------------------------------------------------------------------------------------------------------

def _environment():
    """The values a marker can ask about. They describe the Python that runs the build, which is the one packaged."""
    version = sys.implementation.version
    implementation = f"{version.major}.{version.minor}.{version.micro}"
    if version.releaselevel != "final":
        implementation += version.releaselevel[0] + str(version.serial)
    full = platform.python_version()
    if full.endswith("+"):
        full += "local"                          # a Python built from unreleased source reports, for example, 3.15.0a0+
    return {
        "implementation_name": sys.implementation.name,
        "implementation_version": implementation,
        "os_name": os.name,
        "platform_machine": platform.machine(),
        "platform_python_implementation": platform.python_implementation(),
        "platform_release": platform.release(),
        "platform_system": platform.system(),
        "platform_version": platform.version(),
        "python_full_version": full,
        "python_version": ".".join(platform.python_version_tuple()[:2]),
        "sys_platform": sys.platform,
    }


_MARKER_TOKEN = re.compile(r"""\s*(?:
    (?P<open>\() | (?P<close>\)) |
    (?P<text>'[^']*'|"[^"]*") |
    (?P<op>===|~=|==|!=|<=|>=|<|>|not\s+in\b|in\b) |
    (?P<join>and\b|or\b) |
    (?P<name>[A-Za-z_][A-Za-z0-9_.]*)
)""", re.VERBOSE)


def _marker_tokens(text):
    position, tokens = 0, []
    while position < len(text):
        if text[position:].strip() == "":
            break
        match = _MARKER_TOKEN.match(text, position)
        if not match:
            raise ValueError(f"Cannot read the environment marker {text!r}")
        kind = match.lastgroup
        value = match[kind]
        if kind == "op":
            value = " ".join(value.split())
        tokens.append((kind, value))
        position = match.end()
    return tokens


def _compare(left, operator, right):
    if operator in ("in", "not in"):
        return (left in right) == (operator == "in")
    try:
        Version(left)
        return _clause_holds(Version(left), operator, right)
    except ValueError:
        pass                                     # not version numbers: compare as plain text
    plain = {"==": left == right, "!=": left != right, "<": left < right, "<=": left <= right,
             ">": left > right, ">=": left >= right, "===": left == right}
    if operator not in plain:
        raise ValueError(f"Cannot compare {left!r} {operator} {right!r}")
    return plain[operator]


def marker_holds(marker, extra=""):
    """Whether an environment marker is true here. "extra" is the optional feature being asked for, if any."""
    values = dict(_environment(), extra=extra)
    tokens = _marker_tokens(marker)
    position = 0

    def peek():
        return tokens[position] if position < len(tokens) else (None, None)

    def take():
        nonlocal position
        position += 1
        return tokens[position - 1]

    def operand():
        kind, value = take()
        if kind == "text":
            return value[1:-1], False
        if kind == "name" and value in values:
            return values[value], value == "extra"
        raise ValueError(f"Unknown name {value!r} in the environment marker {marker!r}")

    def term():
        if peek()[0] == "open":
            take()
            result = either()
            if take()[0] != "close":
                raise ValueError(f"Unbalanced brackets in the environment marker {marker!r}")
            return result
        (left, left_extra), (kind, operator), (right, right_extra) = operand(), take(), operand()
        if kind != "op":
            raise ValueError(f"Cannot read the environment marker {marker!r}")
        if left_extra or right_extra:            # names of optional features compare like package names
            left, right = normalize(left), normalize(right)
        return _compare(left, operator, right)

    def both():
        result = term()
        while peek() == ("join", "and"):
            take()
            result = term() and result
        return result

    def either():
        result = both()
        while peek() == ("join", "or"):
            take()
            result = both() or result
        return result

    result = either()
    if position != len(tokens):
        raise ValueError(f"Cannot read the environment marker {marker!r}")
    return result


# ---------------------------------------------------------------------------------------------------------------
# Requirement lines
# ---------------------------------------------------------------------------------------------------------------

_REQUIREMENT = re.compile(r"^\s*(?P<name>[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)\s*(?:\[(?P<extras>[^\]]*)\])?\s*(?P<rest>.*)$")
# Lines that only tell pip where and how to download. They do not change what the program needs.
_DOWNLOAD_OPTIONS = ("-i", "--index-url", "--extra-index-url", "-f", "--find-links", "--no-index", "--trusted-host", "--pre",
                     "--prefer-binary", "--only-binary", "--no-binary", "--require-hashes", "--use-feature", "-c", "--constraint")


class Requirement:
    """One "name[extras] version-rule ; marker" line."""

    def __init__(self, line):
        self.line = line.strip()
        text, _, marker = self.line.partition(";")
        match = _REQUIREMENT.match(text)
        if not match:
            raise ValueError(f"Cannot read the requirement {line.strip()!r}")
        self.name = match["name"]
        self.key = normalize(self.name)
        self.extras = sorted({normalize(extra) for extra in (match["extras"] or "").split(",") if extra.strip()})
        rules = match["rest"].strip()
        if rules.startswith("@"):
            raise ValueError(f"{self.name} is required from a web address or a folder, which cannot be bundled: {self.line}")
        if rules.startswith("(") and rules.endswith(")"):
            rules = rules[1:-1]
        self.rules = rules.strip()
        self.marker = marker.strip()
        satisfies("0", self.rules)               # fails now if the version rule cannot be read

    def applies(self, extras=()):
        """Whether this requirement counts on this computer, for a package that was asked for with these extras."""
        if not self.marker:
            return True
        return any(marker_holds(self.marker, extra) for extra in (*extras, ""))


def read_requirements(path, _including=()):
    """The requirements in a pip requirements file, including any file it pulls in with -r."""
    path = Path(path).resolve()
    if not path.is_file():
        raise BuildProblem(f"The requirements file is missing:\n  {path}")
    if path in _including:
        raise BuildProblem(f"The requirements file includes itself:\n  {path}")
    found = []
    joined = path.read_text(encoding="utf-8-sig").replace("\\\r\n", "").replace("\\\n", "")
    for number, raw in enumerate(joined.splitlines(), 1):
        line = re.sub(r"(^|\s)#.*$", "", raw).strip()
        if not line:
            continue
        where = f"{path.name}, line {number}"
        if line.startswith("-"):
            option, _, value = line.replace("=", " ", 1).partition(" ")
            if option in ("-r", "--requirement"):
                found.extend(read_requirements(path.parent / value.strip(), (*_including, path)))
            elif option not in _DOWNLOAD_OPTIONS:
                raise BuildProblem(f"{where}: this build cannot bundle a requirement written as {line!r}.")
            continue
        line = re.split(r"\s--\S", line, maxsplit=1)[0]          # drop per-line options such as --hash=...
        try:
            found.append(Requirement(line))
        except ValueError as problem:
            raise BuildProblem(f"{where}: {problem}") from None
    return found


# ---------------------------------------------------------------------------------------------------------------
# Finding what is installed, and everything it needs in turn
# ---------------------------------------------------------------------------------------------------------------

def _installed(requirement, needed_by):
    """The installed package that answers a requirement. Raises Unusable when this computer does not have it."""
    try:
        package = importlib.metadata.distribution(requirement.name)
    except importlib.metadata.PackageNotFoundError:
        raise Unusable(f"{requirement.name} is not installed in this Python (needed by {needed_by})") from None
    try:
        fits = satisfies(package.version, requirement.rules)
    except ValueError as problem:
        raise Unusable(f"{requirement.name} {package.version} cannot be checked against {requirement.line!r}: {problem}") from None
    if not fits:
        raise Unusable(f"{requirement.name} {package.version} is installed, but {needed_by} needs {requirement.line}")
    return package


def closure(root, source="requirements.txt"):
    """Every installed package one requirement needs, itself included, as {normalized name: package}.

    Raises Unusable when the requirement, or anything it depends on, is missing or is the wrong version.
    """
    found = {}
    asked = {}                                   # extras already followed for each package
    waiting = [(root, source)]
    while waiting:
        requirement, needed_by = waiting.pop()
        package = _installed(requirement, needed_by)
        found[requirement.key] = package
        followed = asked.get(requirement.key)
        if followed is not None and set(requirement.extras) <= followed:
            continue                             # this package's own needs were already followed with these extras
        asked.setdefault(requirement.key, set()).update(requirement.extras)
        label = f"{package.metadata['Name']} {package.version}"
        for line in package.requires or []:
            try:
                dependency = Requirement(line)
                wanted = dependency.applies(sorted(asked[requirement.key]))
            except ValueError as problem:
                raise Unusable(f"{label} lists a requirement this build cannot read: {problem}") from None
            if wanted:
                waiting.append((dependency, label))
    return found


class Resolution:
    """What the build decided for every line of the requirements file."""

    def __init__(self):
        self.packages = {}       # normalized name -> installed package, for everything that is bundled
        self.roots = []          # (requirement, "bundled" | "left out" | "not for this computer", explanation)

    def left_out(self):
        return [(requirement, why) for requirement, state, why in self.roots if state == "left out"]


def resolve(requirements, optional=()):
    """Decide what to bundle. "optional" holds names of packages the program can run without.

    A required package that cannot be bundled stops the build. An optional one is left out and reported.
    """
    optional = {normalize(name) for name in optional}
    result = Resolution()
    failures = []
    for requirement in requirements:
        try:
            applies = requirement.applies()
        except ValueError as problem:
            raise BuildProblem(f"requirements.txt: {problem}") from None
        if not applies:
            result.roots.append((requirement, "not for this computer", f"its condition is not met here: {requirement.marker}"))
            continue
        try:
            needed = closure(requirement)
        except Unusable as problem:
            if requirement.key in optional:
                result.roots.append((requirement, "left out", str(problem)))
            else:
                failures.append(str(problem))
            continue
        result.packages.update(needed)
        result.roots.append((requirement, "bundled", ""))
    if failures:
        raise BuildProblem("These packages are required and cannot be bundled from this Python:\n  " + "\n  ".join(failures) +
                           "\nInstall them first (python -m pip install -r requirements.txt), then build again.")
    return result


# ---------------------------------------------------------------------------------------------------------------
# Copying an installed package, and describing it for the license notices
# ---------------------------------------------------------------------------------------------------------------

def _record(package):
    """The files pip recorded for a package as (path inside site-packages, file on this computer)."""
    label = f"{package.metadata['Name']} {package.version}"
    files = package.files
    if not files:
        raise BuildProblem(f"{label} has no list of its installed files, so it cannot be copied. "
                           f"Reinstall it with: python -m pip install --force-reinstall {package.metadata['Name']}")
    pairs = []
    for entry in files:
        inside = os.path.normpath(entry.as_posix())
        if os.path.isabs(inside) or inside.split(os.sep)[0] == "..":
            continue             # command-line starters in Scripts: they hold this computer's Python path
        pairs.append((PurePosixPath(Path(inside).as_posix()), Path(package.locate_file(entry))))
    return pairs


def _metadata_folder(pairs):
    for inside, _ in pairs:
        if inside.name == "METADATA" and inside.parent.name.endswith(".dist-info"):
            return inside.parent
    return None


def copy_package(package, site_packages):
    """Copy one installed package into the packaged site-packages folder. Returns (files copied, files missing).

    Left behind: compiled caches (the build makes its own), files outside site-packages, and the note pip keeps
    about where a package was installed from, which can name a folder on the build computer.
    """
    label = f"{package.metadata['Name']} {package.version}"
    pairs = _record(package)
    folder = _metadata_folder(pairs)
    if folder is None:
        raise BuildProblem(f"{label} was not installed from a wheel, so its files cannot be copied reliably. "
                           f"Reinstall it with: python -m pip install --force-reinstall {package.metadata['Name']}")
    origin = package.read_text("direct_url.json")
    try:
        editable = bool(origin) and json.loads(origin).get("dir_info", {}).get("editable") is True
    except (ValueError, AttributeError):
        editable = False
    if editable:
        raise BuildProblem(f"{label} is installed in development (editable) mode. Install it normally before building.")
    copied, missing = [], []
    for inside, source in pairs:
        if "__pycache__" in inside.parts or inside.suffix == ".pyc" or inside == folder / "direct_url.json":
            continue
        if not source.is_file():
            missing.append(inside.as_posix())
            continue
        target = site_packages / inside
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        copied.append(inside)
    return copied, missing


_LICENSE_NAME = re.compile(r"licen[cs]e|copying|notice|authors|copyright", re.IGNORECASE)


def license_files(package):
    """The license texts a package carries in its metadata folder, as (name to save under, file on this computer)."""
    pairs = _record(package)
    folder = _metadata_folder(pairs)
    if folder is None:
        return []
    declared = set()
    for name in package.metadata.get_all("License-File") or []:
        declared.add(folder / "licenses" / name)
        declared.add(folder / name)
    found = []
    for inside, source in pairs:
        if inside.parent != folder and folder not in inside.parents:
            continue
        below = inside.relative_to(folder)
        listed = inside in declared or below.parts[0] == "licenses" or (len(below.parts) == 1 and _LICENSE_NAME.search(below.name))
        if listed and source.is_file():
            found.append((below.relative_to("licenses") if below.parts[0] == "licenses" else below, source))
    return sorted(set(found))


def describe(package):
    """Name, version, license and home page of a package, taken from its own metadata."""
    metadata = package.metadata
    stated = (metadata.get("License-Expression") or "").strip()
    if not stated:
        classifiers = [value.split("::")[-1].strip() for value in metadata.get_all("Classifier") or []
                       if value.startswith("License ::")]
        text = (metadata.get("License") or "").strip()
        # Some packages put their whole license text in this field. Then the classifiers are the short form.
        if text and "\n" not in text and len(text) <= 120:
            stated = text
        elif classifiers:
            stated = "; ".join(classifiers)
        elif text:
            stated = text.splitlines()[0].strip()[:120]
    home = (metadata.get("Home-page") or "").strip()
    if not home:
        links = {}
        for value in metadata.get_all("Project-URL") or []:
            label, _, address = value.partition(",")
            links[label.strip().lower()] = address.strip()
        for label in ("homepage", "home", "home page", "source", "source code", "repository", "github", "documentation"):
            if label in links:
                home = links[label]
                break
        else:
            home = next(iter(links.values()), "")
    return dict(name=metadata["Name"], version=package.version, license=stated or "not stated in the package metadata",
                home_page=home or "not stated in the package metadata")
