"""The agent skills in `skills/`: their generated reference files are current, every method they
name is one the protocol description lists, they keep to the Agent Skills format, and the MCP
adapter serves them read-only over the skills extension with digests that match what it
serves."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import importlib.util
import json
import re
from pathlib import Path
from typing import Any

import pytest

from hertzforge.mcp import skills

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / 'skills'
SKILL_FILES = sorted(SKILLS.glob('*/SKILL.md'))
HAND_WRITTEN = sorted(p for p in SKILLS.rglob('*.md')
                      if not p.read_text(encoding='utf-8').startswith('<!-- Generated'))
#: the endings of file names, which look like a method's name (`run.json`)
FILE_ENDINGS = ('json', 'jsonl', 'md', 'py', 'txt', 'pem', 'toml', 'hforge')


def _maker():
    spec = importlib.util.spec_from_file_location('make_skills', ROOT / 'tools' / 'make_skills.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _interface() -> dict[str, Any]:
    return json.loads((ROOT / 'schema' / 'interface.json').read_text(encoding='utf-8'))


# -- the generated parts -------------------------------------------------------------------------

def test_the_generated_reference_files_are_current():
    maker = _maker()
    files = maker.render(_interface(), maker.load_recipes())
    assert maker.stale(files) == [], (
        'a generated skill reference file is stale or was edited by hand; regenerate them with '
        'python tools/make_skills.py and commit the result')


def test_a_stale_or_hand_edited_file_is_found(tmp_path):
    maker = _maker()
    files = maker.render(_interface(), maker.load_recipes())
    for path, text in files.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding='utf-8')
    assert maker.stale(files, tmp_path) == []
    edited = 'hertzforge-station-agent/references/refusals.md'
    with open(tmp_path / edited, 'a', encoding='utf-8') as out:
        out.write('| `made_up` | edited by hand | | |\n')
    (tmp_path / 'hertzforge-series/references/refusals.md').unlink()
    assert maker.stale(files, tmp_path) == [edited, 'hertzforge-series/references/refusals.md']


def test_a_change_in_the_description_changes_the_generated_files():
    maker = _maker()
    interface = _interface()
    before = maker.render(interface, maker.load_recipes())
    changed = copy.deepcopy(interface)
    method = next(m for m in changed['control']['methods'] if m['name'] == 'random.proceed')
    method['min_level'] = 2
    after = maker.render(changed, maker.load_recipes())
    assert before['hertzforge-station-agent/references/methods.md'] != (
        after['hertzforge-station-agent/references/methods.md'])


def test_the_specify_operations_follow_the_catalog():
    """Every operation offered at a stage is in the file with every param; an operation or a
    param the catalog gains is there at the next run, and a person's act is marked so."""
    maker = _maker()
    interface = copy.deepcopy(_interface())
    specify = interface['analysis']['specify']
    offered = {each['id'] for stage in specify['stages'] for each in stage['operations']}
    assert len(offered) >= 82 and offered == {op['id'] for op in specify['operations']}
    text = maker.specify_operations(interface)
    levels = {op['id']: op['min_level'] for op in interface['analysis']['operations']}
    for op in specify['operations']:
        part = text.split(f'### `{op["id"]}`\n')[1].split('\n### ')[0]
        if levels[op['id']] is None:
            assert 'Never call it' in part and '- `' not in part
        else:
            assert all(f'- `{param["name"]}` (' in part for param in op['params'])
    specify['operations'][0]['params'].append(
        {'name': 'made_up', 'label': 'Made up', 'type': 'number', 'unit': 'Hz'})
    assert '- `made_up` (number, in Hz; required): Made up.' in maker.specify_operations(interface)


@pytest.mark.parametrize('where', ['add', 'remove'])
def test_the_generator_refuses_a_reason_it_does_not_explain(where):
    """A refusal reason the description gains, or loses, without its meaning and action here
    stops the generator, so the skills never lag the service."""
    maker = _maker()
    interface = copy.deepcopy(_interface())
    for method in interface['control']['methods']:
        if where == 'add' and method['name'] == 'random.start':
            method['agent_refusals'].append('made_up_reason')
        if where == 'remove':
            method['agent_refusals'] = [r for r in method['agent_refusals'] if r != 'hold_change']
    with pytest.raises(maker.Stale, match='made_up_reason' if where == 'add' else 'hold_change'):
        maker.refusals(interface)


def test_the_generator_refuses_a_level_or_class_it_does_not_explain():
    maker = _maker()
    interface = copy.deepcopy(_interface())
    interface['control']['classes'].append({'class': 'made_up_class', 'min_level': 1})
    with pytest.raises(maker.Stale, match='made_up_class'):
        maker.levels(interface)


# -- the names the skills use --------------------------------------------------------------------

def known_names(interface: dict[str, Any]) -> tuple[set[str], set[str]]:
    """(every method and event topic the description lists, the namespaces of the methods)."""
    methods = {m['name'] for m in interface['control']['methods']}
    methods |= {m['name'] for m in interface['analysis']['agent_methods']}
    names = methods | {e['topic'] for e in interface['control']['events']}
    names |= {op['id'] for op in interface['analysis']['operations']}
    return names, {n.split('.')[0] for n in methods}


def unknown_names(text: str, interface: dict[str, Any]) -> list[str]:
    """The names in `text` that read as a method (a method's namespace, a dot, a name, or a
    pattern such as `random.*`) and that the description does not list, or that match
    nothing."""
    names, spaces = known_names(interface)
    found = []
    for match in re.finditer(r'(?<![\w.])([a-z][a-z0-9_]*)\.([a-z_*][a-z0-9_.*]*[a-z0-9_*])',
                             text):
        whole, space = match.group(0), match.group(1)
        if space not in spaces or whole.rsplit('.', 1)[-1] in FILE_ENDINGS:
            continue
        if '*' in whole:
            pattern = re.compile(re.escape(whole).replace(r'\*', '[a-z0-9_.]*'))
            if not any(pattern.fullmatch(n) for n in names):
                found.append(whole)
        elif whole not in names:
            found.append(whole)
    return found


@pytest.mark.parametrize('path', HAND_WRITTEN, ids=lambda p: str(p.relative_to(SKILLS)))
def test_every_method_a_skill_names_exists(path):
    """A skill cannot tell an agent to call a method the service does not have."""
    assert unknown_names(path.read_text(encoding='utf-8'), _interface()) == []


def test_a_method_that_does_not_exist_is_found():
    interface = _interface()
    text = ('Call `random.launch`, then random.start, `seat.approved`, `random.*`, `run.json`, '
            '`detail.needs`, `sequence.go*` and `recipe.run`.')
    assert unknown_names(text, interface) == ['random.launch', 'sequence.go*']


# -- the format --------------------------------------------------------------------------------

def test_there_are_skills():
    assert {p.parent.name for p in SKILL_FILES} >= {
        'hertzforge-station-agent', 'hertzforge-approved-run', 'hertzforge-series',
        'hertzforge-run-analysis', 'hertzforge-specify'}


@pytest.mark.parametrize('path', SKILL_FILES, ids=lambda p: p.parent.name)
def test_each_skill_keeps_to_the_agent_skills_format(path):
    skill = skills.load_skill(path.parent)
    assert skill.frontmatter['name'] == path.parent.name
    assert 'allowed-tools' not in skill.frontmatter      # never relied on over MCP
    assert sum(1 for line in path.read_text(encoding='utf-8').splitlines()) < 500
    for link in re.findall(r'\]\(([^)#]+)\)', path.read_text(encoding='utf-8')):
        if '://' not in link:
            assert (path.parent / link).is_file(), f'{path.parent.name} links to {link}'


@pytest.mark.parametrize('path', SKILL_FILES, ids=lambda p: p.parent.name)
def test_the_frontmatter_is_read_as_yaml_reads_it(path):
    yaml = pytest.importorskip('yaml')
    text = path.read_text(encoding='utf-8')
    assert skills.parse_frontmatter(text) == yaml.safe_load(text.split('---\n')[1])


@pytest.mark.parametrize('path', HAND_WRITTEN, ids=lambda p: str(p.relative_to(SKILLS)))
def test_the_skills_are_plain_english_without_dashes(path):
    assert not re.search('[–—]', path.read_text(encoding='utf-8'))


@pytest.mark.parametrize('text, error', [
    ('name: x\n', 'does not begin'),
    ('---\nname: x\n', 'no end'),
    ('---\nname: [x]\n---\n', 'not plain'),
    ('---\nname: true\n---\n', 'not plain'),
    ('---\ndescription: a: b\n---\n', 'not plain'),
    ('---\n- x\n---\n', 'not read'),
    ('---\nname: x\nname: y\n---\n', 'twice'),
])
def test_frontmatter_outside_the_subset_is_refused(text, error):
    with pytest.raises(skills.SkillError, match=error):
        skills.parse_frontmatter(text)


def test_frontmatter_takes_quoted_values_and_metadata():
    text = '---\nname: x\ndescription: "a: b"\nmetadata:\n  version: "1.0"\n  by: me\n---\n'
    assert skills.parse_frontmatter(text) == {
        'name': 'x', 'description': 'a: b', 'metadata': {'version': '1.0', 'by': 'me'}}


def _skill(folder: Path, name: str, frontmatter: str) -> Path:
    (folder / name).mkdir(parents=True)
    (folder / name / 'SKILL.md').write_text(f'---\n{frontmatter}\n---\n\nBody.\n',
                                            encoding='utf-8')
    return folder / name


@pytest.mark.parametrize('name, frontmatter, error', [
    ('a-b', 'name: a-c\ndescription: d', 'not its folder'),
    ('A-b', 'name: A-b\ndescription: d', 'not a skill name'),
    ('a--b', 'name: a--b\ndescription: d', 'not a skill name'),
    ('a-b', 'name: a-b', 'description'),
])
def test_a_skill_that_breaks_the_format_is_refused(tmp_path, name, frontmatter, error):
    with pytest.raises(skills.SkillError, match=error):
        skills.load_skill(_skill(tmp_path, name, frontmatter))


def test_hidden_files_are_not_served_and_the_folder_is_found(tmp_path, monkeypatch):
    folder = _skill(tmp_path, 'a-b', 'name: a-b\ndescription: d')
    (folder / '.DS_Store').write_bytes(b'\0')
    (folder / 'references').mkdir()
    (folder / 'references' / 'x.md').write_text('x', encoding='utf-8')
    monkeypatch.setenv(skills.SKILLS_ENV, str(tmp_path))
    catalog = skills.load()
    assert catalog.folder == tmp_path
    assert sorted(catalog.files) == ['skill://a-b/SKILL.md', 'skill://a-b/references/x.md']
    monkeypatch.setenv(skills.SKILLS_ENV, str(tmp_path / 'none'))
    with pytest.raises(FileNotFoundError):
        skills.load()


def test_the_packaged_skills_are_found(tmp_path, monkeypatch):
    """An installed package carries the skills beside the adapter (the release build copies
    `skills/` there), and they are found when there is no checkout."""
    monkeypatch.delenv(skills.SKILLS_ENV, raising=False)
    monkeypatch.setattr(skills, 'CHECKOUT_SKILLS', tmp_path / 'none')
    monkeypatch.setattr(skills, 'PACKAGED_SKILLS', SKILLS)
    assert skills.find_skills() == SKILLS
    monkeypatch.setattr(skills, 'PACKAGED_SKILLS', tmp_path / 'none')
    assert skills.find_skills() is None
    assert skills.load().skills == {}


# -- served over MCP ------------------------------------------------------------------------------

def _server(catalog: skills.Catalog | None = None):
    from hertzforge.client import Client
    from hertzforge.mcp.server import build

    # no station: the adapter says it cannot connect and serves on
    return build(Client('ws://127.0.0.1:9/', service='control', open_timeout=1.0),
                 skills=catalog)[0]


async def _request(session, method: str, params: dict[str, Any]) -> dict[str, Any]:
    from mcp import types
    from pydantic import TypeAdapter

    return await session.session.send_request(
        types.Request[Any, str](method=method, params=params), TypeAdapter(dict))


def test_a_client_lists_the_skills_and_reads_every_file_with_its_digest():
    """The in-process MCP client sees the extension declared, lists the skills, reads every file
    of each, and every file's size and SHA-256 match what it read and the file in `skills/`."""
    mcp = pytest.importorskip('mcp')
    yaml = pytest.importorskip('yaml')

    async def host() -> None:
        async with mcp.Client(_server()) as session:
            capabilities = session.server_capabilities
            assert capabilities.extensions == {skills.EXTENSION: {}}
            assert capabilities.resources is not None
            assert 'skill://hertzforge-station-agent/SKILL.md' in session.instructions
            assert 'call station_list' in session.instructions
            listed = await _request(session, 'skills/list', {})
            assert listed['ttlMs'] > 0 and listed['cacheScope'] == 'public'
            entries = listed['skills']
            assert sorted(e['uri'] for e in entries) == sorted(
                f'skill://{p.parent.name}/SKILL.md' for p in SKILL_FILES)
            read = 0
            for entry in entries:
                name = entry['uri'].split('/')[2]
                folder = SKILLS / name
                assert entry['frontmatter']['name'] == name
                on_disk = sorted(p.relative_to(folder).as_posix() for p in folder.rglob('*')
                                 if p.is_file() and not p.name.startswith('.'))
                assert sorted(r['uri'] for r in entry['resources']) == sorted(
                    f'skill://{name}/{p}' for p in on_disk)
                for resource in entry['resources']:
                    answer = await session.read_resource(resource['uri'])
                    data = answer.contents[0].text.encode('utf-8')
                    assert len(data) == resource['size']
                    assert resource['digest'] == 'sha256:' + hashlib.sha256(data).hexdigest()
                    path = folder / resource['uri'].split('/', 3)[3]
                    assert data == path.read_bytes()
                    if resource['uri'] == entry['uri']:
                        assert entry['frontmatter'] == yaml.safe_load(
                            data.decode('utf-8').split('---\n')[1])
                    read += 1
                got = await _request(session, 'skills/get', {'uri': entry['uri']})
                assert got['skill'] == entry
            assert read == sum(len(e['resources']) for e in entries) >= len(entries) * 2
            resources = (await session.list_resources()).resources
            assert {str(r.uri) for r in resources} == {
                r['uri'] for e in entries for r in e['resources']}

    asyncio.run(host())


def test_an_unknown_skill_or_file_is_invalid_params():
    mcp = pytest.importorskip('mcp')
    from mcp import MCPError

    async def host() -> None:
        async with mcp.Client(_server()) as session:
            with pytest.raises(MCPError) as error:
                await _request(session, 'skills/get', {'uri': 'skill://made-up/SKILL.md'})
            assert error.value.error.code == -32602
            with pytest.raises(MCPError) as error:
                await _request(session, 'skills/get',
                               {'uri': 'skill://hertzforge-series/references/refusals.md'})
            assert error.value.error.code == -32602
            with pytest.raises(MCPError) as error:
                await session.read_resource('skill://hertzforge-series/made-up.md')
            assert error.value.error.code == -32602
            with pytest.raises(MCPError) as error:
                await _request(session, 'skills/list', {'cursor': 'x'})
            assert error.value.error.code == -32602

    asyncio.run(host())


def test_with_no_skills_the_extension_is_not_declared():
    mcp = pytest.importorskip('mcp')

    async def host() -> None:
        async with mcp.Client(_server(skills.Catalog({}, {}))) as session:
            assert not session.server_capabilities.extensions
            assert 'skill://' not in (session.instructions or '')

    asyncio.run(host())
