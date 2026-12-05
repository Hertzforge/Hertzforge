"""The scalogram as a report shows it: the transient report's template
carries a scalogram block. The math has its own tests (`test_wavelet`).
"""

from __future__ import annotations


def test_the_transient_report_carries_the_scalogram():
    """Brandon's ask (2026-08-28): the 3-D wavelet plot in the
    transient report. The template names the figure and the prose
    references it, so `test_report`'s reference checks hold them to
    each other like every other figure."""
    from hertzforge.core.report import transient_template

    report = transient_template({})
    blocks = report.blocks
    scalograms = [b for b in blocks if b.get('mode') == 'scalogram']
    assert len(scalograms) == 1
    assert scalograms[0]['select'] == 'dim:acceleration', \
        'the control channels, not the drives'
    prose = ' '.join(b.get('text', '') for b in blocks)
    assert '{{figure:Control scalogram}}' in prose, \
        'the text points at the figure it discusses'
