"""An article model as a project holds it: a test article's measured response
at rising levels, and the record of the checks made of it.

`docs/article-model.md` lays the format out, and `hertzforge.io.article_model`
reads it. This object keeps the parts as they were read (the header, the block
of arrays and the check ledger) and checks nothing when it is made, so a
project with a model that was altered still opens. What the model says is read
through `read`, which refuses a model whose hashes do not match; `refusal` is
that reason in words, None for a model that reads.

A model is written once and never edited. Checks add to its ledger, which the
model's hash does not cover.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..io.article_model import ArticleModel as ReadModel

LEDGER_FORMAT = 'hertzforge-model-ledger/1'


def empty_ledger(model_hash: str) -> dict[str, Any]:
    """The ledger of a model that has not been checked."""
    return {'format': LEDGER_FORMAT, 'format_minor': 0, 'model': model_hash, 'entries': []}


class ArticleModel:
    """An article model in a project.

    Parameters
    ----------
    header : mapping
        The model's header, as `model.json` holds it.
    block : bytes
        Its arrays, as `model.bin` holds them.
    ledger : mapping, optional
        The ledger of the checks made of it. A model with none has not been
        checked, and holds a ledger with no entries.
    """

    def __init__(self, header: Mapping[str, Any], block: bytes,
                 ledger: Mapping[str, Any] | None = None) -> None:
        self.header: dict[str, Any] = copy.deepcopy(dict(header))
        self.block: bytes = bytes(block)
        self.ledger: dict[str, Any] = (
            copy.deepcopy(dict(ledger)) if ledger else empty_ledger(self.model_hash))
        #: who brought it into the project, when a file says; kept as read
        self.imported_by: dict[str, Any] | None = None
        #: the surveys a person took of the article after the climb that made
        #: it, from its run's log, oldest first. The model does not change with
        #: them and its hash does not cover them
        self.later_surveys: list[dict[str, Any]] = []
        self._read: ReadModel | None = None
        self._refusal: str | None = None

    @property
    def model_hash(self) -> str:
        """The content hash the header states, which names the model; empty
        when it states none."""
        return str(self.header.get('content_hash', ''))

    @property
    def source(self) -> str:
        """`SIM` or `HARDWARE`, as its provenance says; empty when it does not."""
        held = self.header.get('provenance')
        return str(held.get('source', '')) if isinstance(held, Mapping) else ''

    def read(self) -> ReadModel:
        """The model with every rule of its format checked, its hashes among
        them. Checked once: a model does not change.

        Returns
        -------
        hertzforge.io.article_model.ArticleModel
            The model as its reader gives it.

        Raises
        ------
        hertzforge.io.article_model.ArticleModelError
            When the format does not let a reader take it, saying what failed.
        """
        from ..io import article_model

        if self._refusal is not None:
            raise article_model.ArticleModelError(self._refusal)
        if self._read is None:
            try:
                self._read = article_model.from_parts(self.header, self.block)
            except article_model.ArticleModelError as error:
                self._refusal = str(error)
                raise
        return self._read

    @property
    def refusal(self) -> str | None:
        """Why the model is refused, in words; None for one that reads."""
        from ..io.article_model import ArticleModelError

        try:
            self.read()
        except ArticleModelError as error:
            return str(error)
        return None

    def checks(self) -> dict[str, Any]:
        """The check ledger, once it is found to be one of the format and this
        model's.

        Returns
        -------
        dict
            The ledger: `model`, and `entries`, oldest first.

        Raises
        ------
        hertzforge.io.article_model.ArticleModelError
            When it is not a ledger, or is another model's.
        """
        from ..io import article_model

        return article_model.ledger_of(self.ledger, self.model_hash)

    def describe(self) -> str:
        """A few words on what it holds, for the project tree."""
        if self.refusal is not None:
            return 'refused, not what was written'
        model = self.read()
        g, d, n = len(model.gauges), len(model.drives), len(model.levels)
        return (f'{model.header["identity"]["design"]["name"]}, {g} gauge{"s" * (g != 1)}, '
                f'{d} drive{"s" * (d != 1)}, {n} level{"s" * (n != 1)}')

    def __eq__(self, other: object) -> bool:
        """The same measurement with the same checks and later surveys."""
        return (isinstance(other, ArticleModel) and self.header == other.header
                and self.block == other.block and self.ledger == other.ledger
                and self.later_surveys == other.later_surveys)

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return f'ArticleModel({self.describe()})'
