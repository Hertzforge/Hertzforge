"""Every member of a test's setup is classed as one a seed fills, leaves, or never sets."""

from __future__ import annotations

import json

import pytest

from hertzforge.io.seed_fields import FIELDS, KINDS

from .test_seeds import ROOT

SCHEMA = json.loads((ROOT / 'schema' / 'protocol.schema.json').read_text(encoding='utf-8'))['$defs']
PARAMS = {'random': 'randomConfigureParams', 'sine': 'sineConfigureParams',
          'mixed': 'mixedConfigureParams', 'classical_shock': 'shockConfigureParams',
          'srs': 'srsConfigureParams', 'twr': 'twrConfigureParams',
          'mimo_random': 'mimoSetupParams', 'mimo_shock': 'mimoShockConfigureParams',
          'mimo_sine': 'mimoSineConfigureParams', 'mimo_mixed': 'mimoMixedConfigureParams',
          'mimo_twr': 'mimoTwrConfigureParams', 'playback': 'playbackConfigureParams'}


def _resolved(node):
    while '$ref' in node:
        node = SCHEMA[node['$ref'].split('/')[-1]]
    return node


def _described(node, path=''):
    """The members the schema describes under `node`, each as far down as it goes."""
    node = _resolved(node)
    out, deeper = set(), False
    for each in [node, *(_resolved(o) for key in ('oneOf', 'anyOf', 'allOf')
                         for o in node.get(key, []))]:
        for key, value in each.get('properties', {}).items():
            deeper = True
            out |= _described(value, f'{path}.{key}' if path else key)
        items = each.get('items')
        if isinstance(items, dict) and any('properties' in _resolved(o) for o in [
                items, *_resolved(items).get('oneOf', []), *_resolved(items).get('anyOf', [])]):
            deeper = True
            out |= _described(items, f'{path}.*')
    return out if deeper else {path}


def _held(value, path=''):
    """The members a configuration on file holds."""
    if isinstance(value, dict) and value:
        return {x for key, each in value.items()
                for x in _held(each, f'{path}.{key}' if path else key)}
    if isinstance(value, list) and any(isinstance(each, dict) for each in value):
        return {x for each in value for x in _held(each, f'{path}.*')}
    return {path}


def unclassed(module, paths):
    """Those of `paths` no list names, themselves or by a member under them."""
    known = [name for kind in KINDS for name in FIELDS[module][kind]]
    return sorted(p for p in paths if not any(k == p or k.startswith(f'{p}.') for k in known))


@pytest.mark.parametrize('module', tuple(FIELDS))
def test_every_member_of_a_setup_is_classed(module):
    params = _resolved(SCHEMA[PARAMS[module]])['properties']
    # two modules' setups the schema leaves open: their wire types are compared in the shell's test
    described = _described(params.get('config') or params['setup']) - {''}
    assert described or module in ('mimo_sine', 'mimo_mixed')
    assert unclassed(module, described) == []
    on_file = json.loads((ROOT / 'schema' / 'golden' / 'seeds' / f'{module}.json')
                         .read_text(encoding='utf-8'))
    assert unclassed(module, _held(on_file['base']) | _held(on_file['config'])) == []
    assert unclassed(module, {'control.something_new'}) == ['control.something_new']


@pytest.mark.parametrize('module', tuple(FIELDS))
def test_a_member_has_one_class_and_a_seed_sets_only_what_is_filled(module):
    names = [name for kind in KINDS for name in FIELDS[module][kind]]
    assert len(names) == len(set(names))
    answer = json.loads((ROOT / 'schema' / 'golden' / 'seeds' / f'{module}.json')
                        .read_text(encoding='utf-8'))['answer']
    filled = FIELDS[module]['filled']
    for path in [*(each['path'] for each in [*answer['sets'], *answer['protective']]),
                 *(each['set'] for each in answer['imports'])]:
        path = '.'.join('*' if key.isdigit() else key for key in path.split('.'))
        assert any(k == path or k.startswith(f'{path}.') for k in filled), path


@pytest.mark.parametrize('word', ['ceiling_v', 'abort_v', 'pretest', 'max_vpk', 'drive_vrms',
                                  'coherence'])
def test_no_protective_member_is_said_to_be_filled(word):
    for module, lists in FIELDS.items():
        # how alike a narrowband is stated to be at two controls is a level, not a gate
        assert not [name for name in lists['filled']
                    if word in name and '.statement.' not in name], module
        assert not [name for name in lists['left'] if word in name], module


def test_the_ceiling_rule_of_a_mixed_law_is_never_set():
    """It says how the drive is held under its ceiling, so it is a protection."""
    assert 'law.ceiling_rule.id' in FIELDS['mimo_mixed']['never']
    assert 'law.ceiling_rule.id' not in FIELDS['mimo_mixed']['left']
