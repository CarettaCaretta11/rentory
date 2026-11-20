"""Reservation endpoints (create, list, cancel). Owner: Lull. See docs/tasks/lull.md."""

from fastapi import APIRouter

router = APIRouter(tags=["reservations"])
