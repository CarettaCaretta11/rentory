"""Notification tab endpoints. Owner: Dat. See docs/tasks/dat.md."""

from fastapi import APIRouter

router = APIRouter(prefix="/notifications", tags=["notifications"])
