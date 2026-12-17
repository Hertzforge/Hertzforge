"""The manifest the app's updater reads, and the order the desktop workflow keeps
for the Windows installer the updater runs: signed with the updater's key only
after the Authenticode signatures are made and checked, uploaded with its
signature, and renamed beside it for the manifest."""
from __future__ import annotations

import importlib.util
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
WORKFLOW = ROOT / '.github' / 'workflows' / 'desktop.yml'
SPEC = importlib.util.spec_from_file_location('updater_manifest', ROOT / 'desktop' / 'packaging' / 'updater_manifest.py')
updater_manifest = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(updater_manifest)


def job(name: str) -> str:
    text = WORKFLOW.read_text(encoding='utf-8')
    start = text.index(f'\n  {name}:\n')
    end = text.find('\n  # ', start + 1)
    return text[start:end if end > 0 else len(text)]


def images(folder: pathlib.Path, names: list[str]) -> pathlib.Path:
    for name in names:
        (folder / name).write_bytes(b'archive')
        (folder / f'{name}.sig').write_text(f'signature of {name}\n')
    return folder


def test_the_windows_installer_is_offered_with_its_signature(tmp_path):
    images(tmp_path, ['Hertzforge-macOS-AppleSilicon.app.tar.gz', 'Hertzforge-macOS-Intel.app.tar.gz',
                      'Hertzforge-Windows-x64-setup.exe'])
    assert updater_manifest.main('v9.9.9', str(tmp_path)) == 0
    manifest = json.loads((tmp_path / 'latest.json').read_text())
    assert manifest['version'] == '9.9.9'
    assert sorted(manifest['platforms']) == ['darwin-aarch64', 'darwin-x86_64', 'windows-x86_64']
    windows = manifest['platforms']['windows-x86_64']
    assert windows['url'] == ('https://github.com/Hertzforge/Hertzforge/releases/download/v9.9.9/'
                              'Hertzforge-Windows-x64-setup.exe')
    assert windows['signature'] == 'signature of Hertzforge-Windows-x64-setup.exe'


def test_an_installer_without_its_signature_is_left_out(tmp_path):
    images(tmp_path, ['Hertzforge-macOS-AppleSilicon.app.tar.gz'])
    (tmp_path / 'Hertzforge-Windows-x64-setup.exe').write_bytes(b'installer')
    updater_manifest.main('v9.9.9', str(tmp_path))
    assert list(json.loads((tmp_path / 'latest.json').read_text())['platforms']) == ['darwin-aarch64']


def test_the_update_signature_is_made_over_the_checked_installer_and_uploaded():
    windows = job('windows')
    check = windows.index('verify_windows.ps1 $installer.FullName -Require')
    signed = windows.index('tauri signer sign')
    upload = windows.index('uses: actions/upload-artifact@')
    assert check < signed < upload
    assert 'target/release/bundle/nsis/*-setup.exe.sig' in windows[upload:]
    step = windows[windows.index('- name: The update signature'):windows.index('- name: Size')]
    assert 'secrets.TAURI_SIGNING_PRIVATE_KEY }}' in step
    assert "if: github.repository == 'Hertzforge/Hertzforge'" in step


def test_the_publish_job_names_the_signature_beside_the_installer():
    publish = job('publish')
    assert 'mv "$f" Hertzforge-Windows-x64-setup.exe.sig' in publish
    assert publish.index('*-setup.exe.sig)') < publish.index('*-setup.exe)')
