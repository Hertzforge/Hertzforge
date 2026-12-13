"""The order the desktop workflow's Windows job keeps: the build's downloads run
before the Azure sign-in exists, a release's installer is never published unsigned,
and a signed build is checked file by file before it is uploaded."""
from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
WORKFLOW = ROOT / '.github' / 'workflows' / 'desktop.yml'


def job(name: str) -> str:
    text = WORKFLOW.read_text(encoding='utf-8')
    start = text.index(f'\n  {name}:\n')
    end = text.find('\n  # ', start + 1)
    return text[start:end if end > 0 else len(text)]


def test_the_sign_in_comes_after_the_build_and_before_the_signed_installer():
    windows = job('windows')
    build = windows.index('bash desktop/packaging/build.sh --no-bundle')
    login = windows.index('uses: azure/login@')
    signed = windows.index('bash desktop/packaging/bundle_windows.sh --sign')
    check = windows.index('verify_windows.ps1 $installer.FullName -Require')
    upload = windows.index('uses: actions/upload-artifact@')
    assert build < login < signed < check < upload


def test_the_identity_is_the_release_environments_and_signs_in_by_oidc():
    windows = job('windows')
    assert 'environment: release' in windows
    assert 'id-token: write' in windows
    assert 'client-secret' not in windows
    # the sign-in and the signing run only where the identity can exist
    assert windows.count("if: steps.signing.outputs.sign == 'true'") == 3


def test_a_tag_without_the_identity_fails_and_anything_else_builds_unsigned():
    windows = job('windows')
    decide = windows[windows.index('- name: Whether to sign'):windows.index('uses: actions/setup-dotnet@')]
    assert '[ "$GITHUB_REPOSITORY" = Hertzforge/Hertzforge ]' in decide
    tag = decide.index('refs/tags/v*')
    assert 'exit 1' in decide[tag:decide.index('else', tag)]
    assert 'bash desktop/packaging/bundle_windows.sh\n' in windows


def test_a_release_waits_for_the_signed_installer():
    assert 'needs: [macos, windows, installers]' in job('publish')
    assert 'windows-latest' not in job('installers')


def sign_config(*argv: str) -> dict:
    """The sign config bundle_windows.sh writes, from its own Python, for these paths."""
    import json
    import subprocess
    import sys

    text = (ROOT / 'desktop' / 'packaging' / 'bundle_windows.sh').read_text(encoding='utf-8')
    start = text.index('\n', text.index('> "$CLIENT/tauri.sign.json"')) + 1
    source = text[start:text.index('\nPY\n', start)]
    out = subprocess.run([sys.executable, '-I', '-c', source, *argv],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def test_the_sidecar_reaches_signtool_with_its_drive():
    # Tauri strips the drive from an absolute sidecar path and signtool then reads
    # what is left (/a\...) as an option, so the path is named relative to desktop/.
    config = sign_config(
        r'C:\Kits\signtool.exe', r'D:\a\H\H\target\s\Azure.CodeSigning.Dlib.dll',
        r'D:\a\H\H\target\s\metadata.json', r'D:\a\H\H\target\desktop-stage\bin\sds-control',
        r'D:\a\H\H\desktop')
    assert config['bundle']['externalBin'] == [r'..\target\desktop-stage\bin\sds-control']
    assert config['bundle']['windows']['signCommand']['args'][-1] == '%1'
