"""Loan lifecycle endpoints (review, pickup, return, inspection, history). Owner: Minh."""

from fastapi import APIRouter

router = APIRouter(tags=["loans"])
