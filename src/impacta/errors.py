"""Problems the person running Impacta can put right."""


class UserError(Exception):
    """Something outside Impacta is wrong: a setting, a git ref, a folder it cannot write to.

    Its message says what. The command line, the pytest plugin and the MCP
    server show it by itself, without a traceback.
    """
