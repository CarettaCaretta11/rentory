"""Reservations, per-asset assignments, lending policy snapshots. Owner: Lull (creation side).

Minh owns everything after a reservation exists (review, pickup, return). Agree the columns
together before the first migration, because both of you read/write these rows.
"""
