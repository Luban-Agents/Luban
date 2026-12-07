"""Atomic-skill backend bindings for Luban.

The versioned catalogue declares ``executor`` / ``verifier`` adapter keys while
their ``implementation_status`` is ``backend_pending``.  This package provides
the concrete adapters, one module per role, plus the wiring helper that registers
them on a ``SkillRuntime`` under the exact declared keys.
"""

from atomic_skill_backends.binding import (
    FIRST_BATCH_BINDINGS,
    STUB_ENVIRONMENT_KEY,
    build_stub_atomic_skill_runtime,
)
from atomic_skill_backends.environments import StubWorldEnvironment
from atomic_skill_backends.executors import StubSkillBackend
from atomic_skill_backends.guards import (
    AtomicSemanticGuard,
    semantic_violations,
)
from atomic_skill_backends.verifiers import (
    DetectObjectsVerifier,
    FollowTerrainSegmentVerifier,
    WipeToolStrokeVerifier,
)

__all__ = [
    "AtomicSemanticGuard",
    "DetectObjectsVerifier",
    "FIRST_BATCH_BINDINGS",
    "FollowTerrainSegmentVerifier",
    "STUB_ENVIRONMENT_KEY",
    "StubSkillBackend",
    "StubWorldEnvironment",
    "WipeToolStrokeVerifier",
    "build_stub_atomic_skill_runtime",
    "semantic_violations",
]
