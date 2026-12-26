"""An article model's folder, read into the object a project holds.

The folder is chosen by its `model.json`; the arrays in `model.bin` are read
with it, and so is the ledger of the model's checks when one lies beside the
folder (`article_model.ledger_path`), and the surveys a person took of the
article after the run, when the folder lies in its run's (`later_surveys`). A model whose hashes do not match is not
brought in.
"""

from __future__ import annotations

import datetime
import json
import os
from typing import TYPE_CHECKING, Any

from . import article_model

if TYPE_CHECKING:
    from ..core.article_model import ArticleModel


def sniff(path: str) -> bool:
    """Whether `path` is an article model's header file."""
    if os.path.basename(path) != article_model.HEADER_FILE:
        return False
    try:
        with open(path, encoding='utf-8') as f:
            held = json.load(f)
    except (OSError, ValueError, RecursionError):
        return False
    return (isinstance(held, dict)
            and str(held.get('format', '')).startswith('hertzforge-article-model/'))


#: what an entry of a later survey must say to be shown
_SURVEY = {'label': str, 'message': str, 'verdict': str, 'started_unix': (int, float)}


def _is_a_moment(unix: float) -> bool:
    """Whether a clock reading can be written as a date, in any time zone."""
    try:
        return datetime.date.fromtimestamp(unix).year in range(2, 9999)
    except (ValueError, OverflowError, OSError):
        return False


def later_surveys(folder: str) -> list[dict[str, Any]]:
    """The surveys taken again after the run that made the model in `folder`,
    from the log of the run folder it lies in.

    The control service appends one line of kind `survey_again` for each. A
    folder that lies in no run, or a log that cannot be read, gives none: the
    model stands without them. So does an entry whose time is no date.

    Parameters
    ----------
    folder : str
        The model's folder.

    Returns
    -------
    list of dict
        Each survey as the service wrote it, oldest first.
    """
    run = os.path.dirname(os.path.abspath(folder))
    if not os.path.isfile(os.path.join(run, 'run.json')):
        return []
    out = []
    try:
        with open(os.path.join(run, 'log.jsonl'), encoding='utf-8') as f:
            for line in f:
                if '"survey_again"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue  # a line cut short as it was written
                said = entry.get('data') if isinstance(entry, dict) else None
                if (isinstance(said, dict) and entry.get('kind') == 'survey_again'
                        and all(isinstance(said.get(key), kind)
                                for key, kind in _SURVEY.items())
                        and _is_a_moment(said['started_unix'])):
                    out.append(said)
    except (OSError, UnicodeDecodeError):
        return []
    return out


def load(path: str) -> ArticleModel:
    """Read the model whose header is `path`, with its check ledger.

    Parameters
    ----------
    path : str
        The model's `model.json`.

    Returns
    -------
    hertzforge.core.article_model.ArticleModel
        The model as a project holds it.
    """
    from ..core.article_model import ArticleModel

    folder = os.path.dirname(os.path.abspath(path))
    model = article_model.read(folder)
    beside = article_model.ledger_path(folder)
    ledger = article_model.read_ledger(beside) if os.path.isfile(beside) else None
    with open(os.path.join(folder, article_model.BINARY_FILE), 'rb') as f:
        held = ArticleModel(model.header, f.read(), ledger)
    held.later_surveys = later_surveys(folder)
    held.read()
    held.checks()
    return held
