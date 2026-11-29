"""The pruning CI does before it saves target/: the workspace's own products go,
every dependency's stays, in both of cargo's layouts."""

from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import prune_target

PACKAGES = {'sds-control', 'hertzforge-dsp'}
CRATES = {'sds_control', 'hertzforge_dsp', 'mimo_mixed_protocol'}
H = '0123456789abcdef'


def _plant(target: pathlib.Path, paths: list[str]) -> None:
    for name in paths:
        path = target / name
        if name.endswith('/'):
            path.mkdir(parents=True, exist_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('x')


def _left(target: pathlib.Path) -> set[str]:
    return {p.relative_to(target).as_posix() for p in target.rglob('*') if p.is_file()}


KEPT = [
    f'debug/deps/libserde-{H}.rlib',
    f'debug/deps/serde-{H}.d',
    f'debug/build/serde-{H}/out/x',
    'debug/build/nalgebra/abcdef/out/x',
    f'debug/.fingerprint/serde-{H}/lib-serde',
    f'wasm32-wasip2/release/deps/libwit_bindgen-{H}.rlib',
    'debug/.cargo-lock',
    'CACHEDIR.TAG',
]

GONE = [
    f'debug/deps/libsds_control-{H}.rlib',
    f'debug/deps/sds_control-{H}',
    f'debug/deps/mimo_mixed_protocol-{H}.d',
    f'debug/deps/hertzforge_dsp-{H}.exe',
    f'debug/build/hertzforge-dsp-{H}/out/x',
    f'debug/build/sds-control/{H}/out/mimo_mixed_protocol-{H}',
    f'debug/.fingerprint/sds-control-{H}/lib-sds_control',
    'debug/incremental/sds_control-1/s-1/x',
    'debug/examples/bench',
    'debug/sds-control',
    'debug/sds-control.d',
    'debug/sds-control.exe',
    'debug/libhertzforge_dsp.rlib',
    f'wasm32-wasip2/release/deps/libhertzforge_dsp-{H}.rlib',
    'wasm32-wasip2/release/hertzforge_dsp.wasm',
]


def test_the_workspace_products_go_and_the_dependencies_stay(tmp_path):
    _plant(tmp_path, KEPT + GONE)
    prune_target.prune(tmp_path, PACKAGES, CRATES)
    assert _left(tmp_path) == set(KEPT)


def test_a_dependency_whose_name_starts_like_a_package_stays(tmp_path):
    kept = [f'debug/build/sds-control-extra-{H}/out/x',
            f'debug/deps/libhertzforge_dsp_extra-{H}.rlib']
    _plant(tmp_path, kept)
    assert prune_target.prune(tmp_path, PACKAGES, CRATES) == []
    assert _left(tmp_path) == set(kept)


def test_an_empty_or_missing_target_is_left_as_it_is(tmp_path):
    assert prune_target.prune(tmp_path / 'target', PACKAGES, CRATES) == []
    assert prune_target.prune(tmp_path, PACKAGES, CRATES) == []


def test_the_names_are_every_package_and_every_target_underscored():
    metadata = {'packages': [
        {'name': 'sds-control', 'targets': [{'name': 'sds_control'}, {'name': 'mimo-mixed-protocol'}]},
        {'name': 'hertzforge-dsp', 'targets': [{'name': 'hertzforge_dsp'}]},
    ]}
    packages, crates = prune_target.names(metadata)
    assert packages == {'sds-control', 'hertzforge-dsp'}
    assert crates == {'sds_control', 'mimo_mixed_protocol', 'hertzforge_dsp'}
