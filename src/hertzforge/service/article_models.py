"""`article_model.*`: article models, by path or as objects of the open
project, as the analysis service's requests.

`article_model.read` checks a model and says what it holds;
`article_model.response` forms a level's frequency response and coherence to
draw; `article_model.convert` makes a model of the identification a MIMO Random
run saved; `article_model.simulate` computes one from a plant file, which is a
simulated structure's definition and no measurement. `article_model.ledger`
reads the record of the checks made of a model, and `article_model.verdict` says
how its own last one came out. `article_model.levels`, `.resonances`,
`.exposure`, `.directions` and `.timeline` are what the model's page and the
report show (`hertzforge.core.article_model_reading`). The format,
the formulas and the refusals are `hertzforge.io.article_model`'s. These
requests only read and write files: the analysis service never drives a
station.
"""

from __future__ import annotations

import glob
import os
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from hertzforge.core import article_model_reading as reading
from hertzforge.core.article_model import ArticleModel, empty_ledger
from hertzforge.io import article_model, article_model_convert, article_model_files, data_folder

from . import views as v
from .descriptors import json_type
from .protocol import bad_request, core_refusals, not_found, refused

#: the requests on article models
ARTICLE_MODEL_METHODS = ('article_model.read', 'article_model.response',
                         'article_model.convert', 'article_model.simulate',
                         'article_model.ledger', 'article_model.verdict',
                         'article_model.levels', 'article_model.resonances',
                         'article_model.exposure', 'article_model.directions',
                         'article_model.timeline')

#: how a ledger's name ends, after the name of its model's folder
_LEDGER = '.ledger.json'

#: the requests that read a model in a folder (`path`) or in the open project (`object`)
READS = ('article_model.read', 'article_model.levels', 'article_model.resonances',
         'article_model.exposure', 'article_model.directions', 'article_model.timeline')

#: the params each takes, and what each must be: a type, or a list of one
_NUMBER, _WHOLE = (int, float), (int,)
_NAMED = {_NUMBER: ('a number', 'numbers'), _WHOLE: ('a whole number', 'whole numbers'),
          str: ('text', 'texts')}
PARAMS: dict[str, dict[str, Any]] = {
    'article_model.read': {'path': str, 'object': str},
    'article_model.response': {'path': str, 'level': _WHOLE, 'overall_db': _NUMBER,
                               'gauges': [_WHOLE], 'drives': [_WHOLE]},
    'article_model.convert': {'path': str, 'folder': str, 'out': str, 'name': str, 'serial': str,
                              'quantity_units': [str]},
    'article_model.simulate': {'path': str, 'out': str, 'sample_rate_hz': _NUMBER,
                               'frame_length': _WHOLE, 'band_hz': [_NUMBER],
                               'levels_db': [_NUMBER], 'reference_rms': [_NUMBER],
                               'controls': [_WHOLE], 'frames': _WHOLE},
    'article_model.ledger': {'path': str, 'model': str},
    'article_model.verdict': {'path': str, 'model': str},
    'article_model.levels': {'path': str, 'object': str, 'gauge': _WHOLE, 'drive': _WHOLE},
    'article_model.resonances': {'path': str, 'object': str},
    'article_model.exposure': {'path': str, 'object': str},
    'article_model.directions': {'path': str, 'object': str},
    'article_model.timeline': {'path': str, 'object': str, 'ledger': str}}
#: the params each needs
NEEDED = {**dict.fromkeys(READS, ()), 'article_model.response': ('path',),
          'article_model.convert': ('path', 'folder', 'out'),
          'article_model.simulate': ('path', 'out', 'sample_rate_hz', 'frame_length', 'band_hz'),
          'article_model.ledger': ('path',), 'article_model.verdict': ('path',)}

#: the most curves one plot is given
CURVES = 24


def needs_project(params: Any) -> bool:
    """Whether a request reads the connection's open project (it names an
    `object`)."""
    return isinstance(params, Mapping) and params.get('object') is not None


def request(method: str, params: Any, project: Any = None) -> dict[str, Any]:
    """Answer one `article_model.*` request, run on a worker thread. `project`
    is the connection's open project, or None."""
    given = _checked(method, params)
    with core_refusals():
        try:
            if method in READS:
                return _read(method, given, project)
            return _answer(method, given)
        except FileNotFoundError as error:
            raise not_found(error.args[0] if len(error.args) == 1 else
                            f'no file at {error.filename}') from None


def _answer(method: str, given: dict[str, Any]) -> dict[str, Any]:
    if method == 'article_model.response':
        return response(article_model.read(given['path']), given)
    if method == 'article_model.convert':
        return summary(article_model_convert.from_identification(
            given['path'], given['folder'], given['out'], name=given.get('name'),
            serial=given.get('serial'), quantity_units=given.get('quantity_units')))
    if method in ('article_model.ledger', 'article_model.verdict'):
        return checks(method, given)
    if len(given['band_hz']) != 2:
        raise bad_request(f'{method} "band_hz" is the band\'s two ends')
    kept = {key: given[name] for key, name in
            (('levels', 'levels_db'), ('controls', 'controls'), ('frames', 'frames'),
             ('reference_rms', 'reference_rms')) if name in given}
    if len(kept.get('reference_rms', ())) == 1:
        kept['reference_rms'] = kept['reference_rms'][0]  # one for every control
    return summary(article_model_convert.from_plant_file(
        given['path'], given['out'], sample_rate=given['sample_rate_hz'],
        frame_length=given['frame_length'], band_hz=given['band_hz'], **kept))


def _read(method: str, given: dict[str, Any], project: Any) -> dict[str, Any]:
    """What a model in a folder or in the project says. Its hashes are checked
    first, whatever is asked: a model that was altered answers nothing."""
    if ('path' in given) == ('object' in given):
        raise bad_request(f'{method} needs "path", a model\'s folder, or "object", the name of '
                          'one in the open project, and not both')
    held = None
    if 'object' in given:
        held = _held(given['object'], project)
        if 'ledger' in given:
            raise bad_request(f'{method} "ledger" is for a model by its "path"; one in the '
                              'project keeps its own')
        model = held.read()
    else:
        model = article_model.read(given['path'])
    if method == 'article_model.read':
        said = summary(model, held.later_surveys if held is not None else None)
        if held is not None:
            del said['path']
            said['object'] = given['object']
        return said
    head = {'content_hash': model.content_hash, 'source': model.header['provenance']['source']}
    if method == 'article_model.levels':
        return {**head, **levels(model, given)}
    if method == 'article_model.resonances':
        return {**head, **reading.resonance_tracks(model)}
    if method == 'article_model.exposure':
        return {**head, **reading.exposure(model),
                'level_reference': model.header['level_reference']}
    if method == 'article_model.directions':
        return {**head, 'levels': reading.directions(model)}
    if held is not None:
        ledger = held.checks()
    else:
        ledger = _ledger_beside(model, given)
    return {**head, 'newer': article_model.newer_ledger(ledger),
            **reading.timeline(ledger),
            'copies': reading.copies(ledger, _other_copies(model))}


def _held(name: str, project: Any) -> ArticleModel:
    """The article model the open project holds as `name`."""
    if project is None:
        raise refused('no project is open')
    if name not in project:
        raise not_found(f'the project has no object {name!r}')
    if not isinstance(project[name], ArticleModel):
        raise refused(f'{name} is not an article model')
    return project[name]


def _ledger_beside(model: article_model.ArticleModel,
                   given: Mapping[str, Any]) -> dict[str, Any]:
    """The ledger of a model in a folder: the one named, or the one beside the
    folder. With none there it has not been checked."""
    path = given.get('ledger') or article_model.ledger_path(model.folder)
    if 'ledger' not in given and not os.path.isfile(path):
        return empty_ledger(model.content_hash)
    return article_model.ledger_of(article_model.read_ledger(path), model.content_hash)


def _other_copies(model: article_model.ArticleModel) -> dict[str, dict[str, Any]]:
    """The ledgers of the model's other copies in the data folder, by the copy's
    folder: beside a run's model, or beside the one a prepared series holds. A
    ledger that cannot be read is another screen's to tell of."""
    root = data_folder.data_root()
    own = None if model.folder is None else os.path.realpath(article_model.ledger_path(model.folder))
    found = {}
    for path in sorted({*glob.glob(os.path.join(glob.escape(root), '*', f'*{_LEDGER}')),
                        *glob.glob(os.path.join(glob.escape(root), '*', '*', f'*{_LEDGER}'))}):
        if os.path.realpath(path) == own:
            continue
        try:
            found[path.removesuffix(_LEDGER)] = article_model.ledger_of(
                article_model.read_ledger(path), model.content_hash)
        except (article_model.ArticleModelError, OSError, ValueError):
            continue
    return found


def _checked(method: str, params: Any) -> dict[str, Any]:
    """The params given, each of its type and none unknown; a null is one left
    out, and a path is made whole."""
    if not isinstance(params, Mapping):
        raise bad_request(f'{method} "params" must be an object, not {json_type(params)}')
    known = PARAMS[method]
    extra = sorted(set(params) - set(known))
    if extra:
        raise bad_request(f'{method} takes {", ".join(map(repr, known))}; it has no '
                          f'{", ".join(map(repr, extra))}')
    given = {key: value for key, value in params.items() if value is not None}
    for key in NEEDED[method]:
        if key not in given:
            raise bad_request(f'{method} needs "{key}"')

    def fits(value: Any, kind: Any) -> bool:
        return isinstance(value, kind) and not isinstance(value, bool)

    for key, value in given.items():
        kind = known[key]
        if isinstance(kind, list):
            if not isinstance(value, list) or not all(fits(item, kind[0]) for item in value):
                raise bad_request(f'{method} "{key}" is a list of '
                                  f'{_NAMED[kind[0]][1]}, not {json_type(value)}')
        elif not fits(value, kind) or (kind is str and not value.strip()):
            raise bad_request(f'{method} "{key}" is {_NAMED[kind][0]}, not {json_type(value)}')
        if key in ('path', 'folder', 'out', 'ledger'):
            given[key] = os.path.abspath(os.path.expanduser(value.strip()))
    return given


def summary(model: article_model.ArticleModel,
            later: Sequence[Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """What a model holds, in its header's own words, once it is read: its
    hashes are verified, or there is no answer. The surveys taken after its run
    are `later`, or those its folder's run logged."""
    header = model.header
    identity = header['identity']
    levels = []
    for i, level in enumerate(model.levels):
        said = {'level': i, 'kind': level['signal']['kind'],
                **{key: level[key] for key in ('reached', 'asked_db', 'drive_rms_v',
                                               'time_at_level_s', 'time_basis', 'resonances')
                   if key in level}}
        if 'random' in level:
            formed = model.response(i)
            said['directions'] = {
                'measured': int(np.count_nonzero(formed.measured)),
                'carried': int(np.count_nonzero(~formed.measured & (formed.source >= 0))),
                'unknown': int(np.count_nonzero(formed.source < 0))}
        levels.append(said)
    out = {'path': model.folder, 'content_hash': model.content_hash, 'verified': True,
           'ignored': list(model.ignored), 'design': identity['design'],
           'channels': model.channels, 'station': identity['setup']['station'],
           'provenance': header['provenance'], 'made_words': reading.made_words(model),
           'measured_words': reading.moment(header['provenance']['measured']), 'grid': header['grid'],
           'storage': header['storage'], 'level_reference': header['level_reference'],
           'levels': levels, 'highest_level': model.highest_level(),
           'validity': header['validity']}
    climbed = reading.climb(model, article_model_files.later_surveys(model.folder)
                            if later is None and model.folder else later or ())
    if climbed is not None:
        out['climb'] = climbed
    if 'unit' in identity:
        out['unit'] = identity['unit']
    if 'declared' in identity['setup']:
        out['declared'] = identity['setup']['declared']
    return out


def checks(method: str, given: Mapping[str, Any]) -> dict[str, Any]:
    """A model's check ledger, or the verdict of its last own entry."""
    ledger = article_model.read_ledger(given['path'])
    if given.get('model', ledger['model']) != ledger['model']:
        raise refused(f'{given["path"]} is the ledger of {ledger["model"]}, not of '
                      f'{given["model"]}')
    last = article_model.last_own(ledger)
    out = {'path': given['path'], 'model': ledger['model'],
           'newer': article_model.newer_ledger(ledger),
           'verdict': article_model.last_verdict(ledger)}
    if method == 'article_model.verdict':
        return {**out, 'entry': last, 'checks': len(ledger['entries'])}
    return {**out, 'own': None if last is None else last['seq'], 'entries': ledger['entries']}


def _chosen(rows: list[dict[str, Any]], asked: list[int] | None, what: str) -> list[int]:
    """The places of the channels asked for among `rows`, all when none is."""
    channels = [row['channel'] for row in rows]
    if asked is None:
        return list(range(len(rows)))
    for channel in asked:
        if channel not in channels:
            raise refused(f'the model has no {what} on channel {channel}; its {what}s are on '
                          f'{", ".join(map(str, channels))}')
    if not asked:
        raise bad_request(f'article_model.response "{what}s" names no channel')
    return [channels.index(channel) for channel in dict.fromkeys(asked)]


def response(model: article_model.ArticleModel, given: Mapping[str, Any]) -> dict[str, Any]:
    """A level's frequency response and coherence, to draw."""
    if 'level' in given and 'overall_db' in given:
        raise bad_request('article_model.response takes "level", a level\'s number, or '
                          '"overall_db", the response to read near, not both')
    outside = None
    if 'overall_db' in given:
        choice = model.nearest_level(given['overall_db'])
        level, outside = choice.level, choice.outside
    else:
        level = given.get('level', model.highest_level())
    formed = model.response(level)
    gauges = _chosen(model.gauges, given.get('gauges'), 'gauge')
    drives = _chosen(model.drives, given.get('drives'), 'drive')

    pairs = [(g, d) for g in gauges for d in drives]
    x = formed.frequency
    # a line whose response is not formed is a gap in the curve
    size, angle = np.abs(formed.frf), np.degrees(np.angle(formed.frf))
    coherence = model.multiple_coherence(level)
    hz = v.axis('Frequency', 'Hz', 'log' if x[0] > 0 else 'linear')
    units = list(dict.fromkeys(f'{model.gauges[g]["units"]}/V' for g in gauges))
    unit = units[0] if len(units) == 1 else None
    drawn = pairs[:CURVES]

    def name(g: int, d: int) -> str:
        said = f'{model.gauges[g]["label"]} / {model.drives[d]["label"]}'
        return said if unit is not None else f'{said} ({model.gauges[g]["units"]}/V)'

    heading = f'Level {level}, {model.overall_db(level):.1f} dB'
    with_autospectrum = [g for g in gauges if np.isfinite(coherence[:, g]).all()][:CURVES]
    views = [
        v.spectrum(f'Frequency Response, {heading}', hz, v.axis('Magnitude', unit, 'log'),
                   [v.drawable(name(g, d), 'measured', x, size[:, g, d], positive=True)
                    for g, d in drawn], link='article_model'),
        v.spectrum(f'Phase, {heading}', hz, v.axis('Phase', 'deg', 'linear'),
                   [v.drawable(name(g, d), 'measured', x, angle[:, g, d])
                    for g, d in drawn], link='article_model')]
    if with_autospectrum:
        views.append(v.spectrum(
            f'Multiple Coherence, {heading}', hz, v.axis('Coherence', None, 'linear'),
            [v.series(model.gauges[g]['label'], 'measured', x, coherence[:, g])
             for g in with_autospectrum], link='article_model'))
    return {'content_hash': model.content_hash, 'source': model.header['provenance']['source'],
            'level': level, 'reached_db': model.overall_db(level), 'outside': outside,
            'gauges': [model.gauges[g]['channel'] for g in gauges],
            'drives': [model.drives[d]['channel'] for d in drives],
            'curves': len(pairs), 'drawn': len(drawn),
            'frequency': x, 'direction_source': formed.source.astype(np.int32),
            'usable': model.usable.astype(np.uint8), 'views': views}


def levels(model: article_model.ArticleModel, given: Mapping[str, Any]) -> dict[str, Any]:
    """One gauge's response to one drive at every level, over each other: the
    magnitude, the phase and the gauge's multiple coherence, a curve a level,
    the quietest first."""
    first = reading.path_channels(model)
    gauge, drive = given.get('gauge', first[0]), given.get('drive', first[1])
    (g,), (d,) = (_chosen(model.gauges, [gauge], 'gauge'), _chosen(model.drives, [drive], 'drive'))
    x = model.frequency
    rows, size, angle, coherence = [], [], [], []
    for row in reading.path_at_levels(model, g, d):
        frf, seen, name = row.pop('frf'), row.pop('coherence'), row['name']
        rows.append(row)
        size.append(v.drawable(name, 'measured', x, np.abs(frf), positive=True))
        angle.append(v.drawable(name, 'measured', x, np.degrees(np.angle(frf))))
        coherence.append(v.drawable(name, 'measured', x, seen))
    at, by = model.gauges[g], model.drives[d]
    hz = v.axis('Frequency', 'Hz', 'log' if x[0] > 0 else 'linear')
    pair = f'{at["label"]} / {by["label"]}'
    views = [
        v.spectrum(f'Frequency Response, {pair}', hz,
                   v.axis('Magnitude', f'{at["units"]}/V', 'log'), size, link='article_model'),
        v.spectrum(f'Phase, {pair}', hz, v.axis('Phase', 'deg', 'linear'), angle,
                   link='article_model')]
    # a gauge with no stored autospectrum has no coherence to draw
    if any(len(series['x']) for series in coherence):
        views.append(v.spectrum(f'Multiple Coherence, {at["label"]}', hz,
                                v.axis('Coherence', None, 'linear'), coherence,
                                link='article_model'))
    usable = x[model.usable]
    return {'gauge': gauge, 'drive': drive, 'levels': rows,
            'others': [{'level': i, 'kind': level['signal']['kind']}
                       for i, level in enumerate(model.levels) if 'random' not in level],
            'valid_hz': [float(usable[0]), float(usable[-1])], 'views': views}
