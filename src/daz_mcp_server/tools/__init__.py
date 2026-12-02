"""Tool modules for the DAZ MCP server.

Importing each module here registers its @mcp.tool() decorators.
server.py does: from . import tools
"""

from . import spatial       # noqa: F401
from . import transform     # noqa: F401
from . import scene         # noqa: F401
from . import figure        # noqa: F401
from . import morph         # noqa: F401
from . import camera_light  # noqa: F401
from . import render        # noqa: F401
from . import animation     # noqa: F401
from . import material      # noqa: F401
from . import utility       # noqa: F401
from . import content       # noqa: F401
from . import cinematic_camera       # noqa: F401
from . import cinematic_performance  # noqa: F401
from . import cinematic_look         # noqa: F401
from . import node_config            # noqa: F401
from . import wardrobe      # noqa: F401
from . import workflow      # noqa: F401
from . import hair          # noqa: F401
from . import shell         # noqa: F401
from . import recipe        # noqa: F401
