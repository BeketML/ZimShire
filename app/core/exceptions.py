"""Application exceptions."""


class ZimShireError(Exception):
    """Base for all application-level exceptions."""


class NotFoundError(ZimShireError):
    """The requested entity does not exist."""


class AgentPlanError(ZimShireError):
    """The orchestrator failed to produce a valid plan."""
