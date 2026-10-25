"""The Wavefront programs Oriole drives over TCP, one package per version, side by side: wf4 (Wavefront IV) and wf5
(Wavefront V, not ready yet). Each implements base.Wavefront; tcp holds what every version's link shares, winproc and
qtini what their programs may share (processes and windows of this PC, QSettings files).
"""
from __future__ import annotations

from .base import Process, Wavefront
from .tcp import Answer, LinkError
from .wf4 import WavefrontIV
from .wf5 import WavefrontV

VERSIONS: dict[str, type[Wavefront]] = {cls.KEY: cls for cls in (WavefrontIV, WavefrontV)}
DEFAULT = WavefrontIV.KEY


def version(key: str) -> type[Wavefront]:
    """The Wavefront of ``key`` ("IV", "V"); the default one for a key unknown or not ready yet."""
    cls = VERSIONS.get(key)
    return cls if cls is not None and cls.READY else VERSIONS[DEFAULT]


__all__ = ["Answer", "DEFAULT", "LinkError", "Process", "VERSIONS", "Wavefront", "WavefrontIV", "WavefrontV", "version"]
