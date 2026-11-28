"""MCP server wrapping the DazScriptServer HTTP API for DAZ Studio.

Entry point: ``daz-mcp-server`` (defined in pyproject.toml).

All tool registrations happen when ``daz_mcp_server.tools`` is imported;
each sub-module decorates its functions with ``@mcp.tool()`` on the shared
FastMCP instance from ``_mcp.py``. ``@mcp.tool()`` is transparent (it
returns the original async function, not a wrapper), so re-exporting those
names here via ``import *`` gives back the same directly-callable
coroutine functions the modules define — this is the compatibility surface
any external caller importing from ``daz_mcp_server.server`` directly
(rather than reaching into ``daz_mcp_server.tools.<module>``) expects.
Without it, every name below raises ImportError from here even though the
tool is correctly registered on the live ``mcp`` instance. The test suite
imports from each ``daz_mcp_server.tools.<module>`` directly instead (see
the repo's development guide), not from here.
"""

from ._mcp import mcp  # noqa: F401 — creates the FastMCP instance + lifespan
from . import tools  # noqa: F401 — registers all @mcp.tool() functions  # pylint: disable=unused-import
from . import _prompts  # noqa: F401 — registers the workflow prompts  # pylint: disable=unused-import
from ._profile import configure_profile


ACTIVE_PROFILE = configure_profile(mcp)

# Re-export every tool function so `from daz_mcp_server.server import daz_x`
# keeps working regardless of which tools/<module>.py it actually lives in.
# tests/test_server_reexports.py fails if a tools module is missing here.
from .tools.spatial import *  # noqa: F401,F403
from .tools.transform import *  # noqa: F401,F403
from .tools.scene import *  # noqa: F401,F403
from .tools.figure import *  # noqa: F401,F403
from .tools.morph import *  # noqa: F401,F403
from .tools.camera_light import *  # noqa: F401,F403
from .tools.render import *  # noqa: F401,F403
from .tools.animation import *  # noqa: F401,F403
from .tools.material import *  # noqa: F401,F403
from .tools.utility import *  # noqa: F401,F403
from .tools.content import *  # noqa: F401,F403
from .tools.cinematic_camera import *  # noqa: F401,F403
from .tools.cinematic_performance import *  # noqa: F401,F403
from .tools.cinematic_look import *  # noqa: F401,F403
from .tools.node_config import *  # noqa: F401,F403
from .tools.wardrobe import *  # noqa: F401,F403
from .tools.hair import *  # noqa: F401,F403
from .tools.shell import *  # noqa: F401,F403
from .tools.workflow import *  # noqa: F401,F403
from .tools.recipe import *  # noqa: F401,F403


def main() -> None:
    """Run the FastMCP server (stdio transport)."""
    mcp.run()


if __name__ == "__main__":
    main()
