"""An article model's folder, read into the object a project holds.

The folder is chosen by its `model.json`; the arrays in `model.bin` are read
with it, and so is the ledger of the model's checks when one lies beside the
folder (`article_model.ledger_path`). A model whose hashes do not match is not
brought in.
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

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
    held.read()
    held.checks()
    return held
