"""The demonstration package names every model it holds: `__all__` and
the docstring list each module, so `from hertzforge.demo import *` and a
reader of the docstring both find all of them."""

from __future__ import annotations

import pkgutil

from hertzforge import demo


def test_every_demonstration_is_listed_and_named():
    modules = {info.name for info in pkgutil.iter_modules(demo.__path__)}
    assert set(demo.__all__) == modules | {'color_groups'}
    assert len(demo.__all__) == len(set(demo.__all__))
    for name in modules:
        assert f'`{name}`' in demo.__doc__, name
