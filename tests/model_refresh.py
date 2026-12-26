"""A refresh of an article model, as a check after a test leaves it (`docs/article-model.md`,
"Refreshes")."""

from __future__ import annotations

import copy

from hertzforge.core import article_model as am


def refresh_of(measured: am.ArticleModel, burst: am.ArticleModel) -> am.ArticleModel:
    """`burst` kept as a refresh of `measured`."""
    header = copy.deepcopy(burst.header)
    header['provenance'].update(made_by='refreshed', parent_model=measured.model_hash)
    header['content_hash'] = am.header_hash(header)
    made = am.ArticleModel(header, burst.block)
    made.set_ledger(am.checked_now(made, am.CURRENT))
    return made
