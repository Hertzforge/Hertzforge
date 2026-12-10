"""The adapter's skills: the agent playbook in `skills/`, served read-only over the MCP skills
extension (`io.modelcontextprotocol/skills`).

Each folder with a `SKILL.md` is one skill in the Agent Skills format. Every file of it is a
resource, `skill://<name>/<path>`, read with `resources/read`; `skills/list` and `skills/get`
answer each skill's entry: the `SKILL.md` frontmatter as written, and every file's URI, size and
SHA-256 digest. The files are read once, when the adapter starts, and served from memory, so
what is served is what the digests describe for as long as the adapter runs. Nothing here needs
the MCP SDK.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: the extension's identifier, under the server's capabilities
EXTENSION = 'io.modelcontextprotocol/skills'
#: the scheme of the skills' resources
SCHEME = 'skill://'
#: where the skills are found in a checkout of the repository
CHECKOUT_SKILLS = Path(__file__).resolve().parents[3] / 'skills'
#: where the skills are found in an installed package: the release build copies `skills/` here
PACKAGED_SKILLS = Path(__file__).resolve().parent / 'agent_skills'
#: the environment variable naming the skills' folder, when not in a checkout
SKILLS_ENV = 'HERTZFORGE_SKILLS'
#: the extension's limits on one skill: its files, and their bytes together
MAX_FILES = 512
MAX_BYTES = 16 * 1024 * 1024
#: the skill an agent reads first, which the server's instructions point to
FIRST = 'hertzforge-station-agent'
#: how long a host may take a listing or an entry as current, in milliseconds
TTL_MS = 3_600_000

NAME = re.compile(r'[a-z0-9]+(-[a-z0-9]+)*')
_KEY = re.compile(r'([a-z][a-z0-9_-]*):(?: (.*))?')
#: plain YAML values this reader refuses rather than read differently from YAML
_NOT_PLAIN = re.compile(r'''^[\[\]{}&*!|>'%@`#,?:-]|: | #|^(true|false|null|yes|no|on|off|~)$|'''
                        r'''^[-+]?(\d|\.\d)''', re.IGNORECASE)
_MIME = {'.md': 'text/markdown', '.json': 'application/json', '.txt': 'text/plain'}


class SkillError(ValueError):
    """A skill that breaks the Agent Skills format or the extension's limits."""


@dataclass(frozen=True)
class SkillFile:
    """One file of a skill: its `uri`, its `data`, and their `digest` (`sha256:<hex>`) and
    `size` in bytes."""

    uri: str
    path: str
    data: bytes = field(repr=False)
    digest: str
    size: int
    mime_type: str


@dataclass(frozen=True)
class Skill:
    """One skill: its `name`, the `uri` of its `SKILL.md`, its `frontmatter` and its
    `files`, `SKILL.md` among them."""

    name: str
    uri: str
    frontmatter: dict[str, Any]
    files: tuple[SkillFile, ...]

    def entry(self) -> dict[str, Any]:
        """The skill's entry, as `skills/list` and `skills/get` answer it."""
        return {'uri': self.uri, 'frontmatter': self.frontmatter,
                'resources': [{'uri': f.uri, 'digest': f.digest, 'size': f.size}
                              for f in self.files]}


@dataclass(frozen=True)
class Catalog:
    """The skills served, by their `SKILL.md` URI, and every file by its URI. `folder` is
    where they were read from, None when there were none."""

    skills: dict[str, Skill]
    files: dict[str, SkillFile]
    folder: Path | None = None


def parse_frontmatter(text: str) -> dict[str, Any]:
    """The YAML frontmatter at the top of a `SKILL.md`, as a JSON object. Read is the subset
    the skills are written in: `key: value` on one line each, with a plain or double-quoted
    value, and `key:` with an indented block of such lines under it (`metadata`). Anything
    else, or a plain value YAML would read as other than text, is a `SkillError`."""
    if not text.startswith('---\n'):
        raise SkillError('SKILL.md does not begin with a frontmatter block (---)')
    end = text.find('\n---\n', 3)
    if end < 0:
        raise SkillError('SKILL.md\'s frontmatter block has no end (---)')
    out: dict[str, Any] = {}
    block: dict[str, Any] | None = None
    for line in text[4:end].split('\n'):
        if not line.strip():
            continue
        indented = line.startswith('  ')
        match = _KEY.fullmatch(line.strip())
        if match is None or (indented and block is None):
            raise SkillError(f'frontmatter line not read: {line!r}')
        key, value = match.group(1), match.group(2)
        target = block if indented and block is not None else out
        if not indented:
            block = None
        if key in target:
            raise SkillError(f'frontmatter key {key!r} given twice')
        if value is None or not value.strip():
            if indented:
                raise SkillError(f'frontmatter line not read: {line!r}')
            block = target[key] = {}
            continue
        target[key] = _scalar(value.strip(), line)
    return out


def _scalar(value: str, line: str) -> str:
    if value.startswith('"'):
        try:
            text = json.loads(value)
        except json.JSONDecodeError as error:
            raise SkillError(f'frontmatter value not read: {line!r}') from error
        if not isinstance(text, str):
            raise SkillError(f'frontmatter value not read: {line!r}')
        return text
    if _NOT_PLAIN.search(value):
        raise SkillError(f'frontmatter value is not plain text; quote it: {line!r}')
    return value


def check_frontmatter(name: str, frontmatter: dict[str, Any]) -> None:
    """Refuse (`SkillError`) frontmatter that breaks the Agent Skills format: `name` the
    folder's, 1 to 64 lowercase letters, digits and single hyphens; `description` 1 to 1024
    characters; `compatibility`, when given, at most 500."""
    given = frontmatter.get('name')
    if given != name:
        raise SkillError(f'skill {name}: its name is {given!r}, not its folder\'s')
    if not (1 <= len(name) <= 64 and NAME.fullmatch(name)):
        raise SkillError(f'skill {name}: not a skill name')
    description = frontmatter.get('description')
    if not isinstance(description, str) or not 1 <= len(description) <= 1024:
        raise SkillError(f'skill {name}: its description must be 1 to 1024 characters')
    compatibility = frontmatter.get('compatibility')
    if compatibility is not None and not (isinstance(compatibility, str)
                                          and 1 <= len(compatibility) <= 500):
        raise SkillError(f'skill {name}: its compatibility must be 1 to 500 characters')
    metadata = frontmatter.get('metadata')
    if metadata is not None and not (isinstance(metadata, dict) and all(
            isinstance(v, str) for v in metadata.values())):
        raise SkillError(f'skill {name}: its metadata must map names to text')


def _paths(folder: Path) -> Iterable[Path]:
    """Every file under `folder`, by its path, leaving out hidden files and folders."""
    for path in sorted(folder.rglob('*')):
        relative = path.relative_to(folder)
        if any(part.startswith('.') or part == '__pycache__' for part in relative.parts):
            continue
        if path.is_symlink():
            raise SkillError(f'{path} is a link; a skill holds plain files')
        if path.is_file():
            yield path


def load_skill(folder: Path) -> Skill:
    """The skill in `folder`, its files read now."""
    name = folder.name
    files = []
    for path in _paths(folder):
        relative = path.relative_to(folder).as_posix()
        data = path.read_bytes()
        files.append(SkillFile(
            uri=f'{SCHEME}{name}/{relative}', path=relative, data=data,
            digest='sha256:' + hashlib.sha256(data).hexdigest(), size=len(data),
            mime_type=_MIME.get(path.suffix, 'text/plain')))
    skill_md = next((f for f in files if f.path == 'SKILL.md'), None)
    if skill_md is None:
        raise SkillError(f'skill {name}: no SKILL.md')
    frontmatter = parse_frontmatter(skill_md.data.decode('utf-8'))
    check_frontmatter(name, frontmatter)
    if len(files) > MAX_FILES or sum(f.size for f in files) > MAX_BYTES:
        raise SkillError(f'skill {name}: over the extension\'s limits ({MAX_FILES} files, '
                         f'{MAX_BYTES} bytes)')
    return Skill(name=name, uri=skill_md.uri, frontmatter=frontmatter, files=tuple(files))


def find_skills(path: str | Path | None = None) -> Path | None:
    """The skills' folder: `path` when given, else the folder the environment names
    (`HERTZFORGE_SKILLS`), else `skills/` of this checkout, else the copy an installed package
    carries; None when there is none. `FileNotFoundError` when a folder named is not there."""
    named = path or os.environ.get(SKILLS_ENV)
    if named:
        found = Path(named).expanduser()
        if not found.is_dir():
            raise FileNotFoundError(f'no skills folder at {found}')
        return found
    for folder in (CHECKOUT_SKILLS, PACKAGED_SKILLS):
        if folder.is_dir():
            return folder
    return None


def load(path: str | Path | None = None) -> Catalog:
    """Every skill in the skills' folder (`find_skills`), read now; an empty catalog when
    there is no folder."""
    folder = find_skills(path)
    if folder is None:
        return Catalog({}, {})
    skills: dict[str, Skill] = {}
    files: dict[str, SkillFile] = {}
    for skill_md in sorted(folder.glob('*/SKILL.md')):
        skill = load_skill(skill_md.parent)
        skills[skill.uri] = skill
        files.update({f.uri: f for f in skill.files})
    return Catalog(skills, files, folder)
