"""Every module that registers a CLI command is imported here."""
from . import split  # noqa: F401,E402
from . import fix, dedupe  # noqa: F401,E402
from . import check  # noqa: F401,E402
from . import theme  # noqa: F401,E402
from . import heal  # noqa: F401,E402
from . import monitor, governor, notify  # noqa: F401,E402
