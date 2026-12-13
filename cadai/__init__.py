"""cadai - offline prompt-to-CAD pipeline for engineering drawings.

The pipeline is deliberately layered so each part can be replaced:

    prompt -> planner -> drawing spec (IR) -> rules -> backend -> artifact

Only the standard library is used, so an air-gapped Windows machine with
MicroStation V8i needs nothing beyond Python 3.10+.
"""

__version__ = "0.6.1"
SPEC_VERSION = 1
