"""FastAPI dependency factories for service injection."""

from __future__ import annotations

from fastapi import Request

from app.modules.messages.turn_service import TurnOrchestrationService


def get_turn_service(request: Request) -> TurnOrchestrationService:
    return TurnOrchestrationService(request.app.state.graph, request.app.state.store)
