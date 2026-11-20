"""Item types and individual assets. Owner: Lull. See docs/tasks/lull.md.

Suggested starting point (your call):
  ItemType(id, provider_id -> organizations.id, name, description, precautions, lending_target,
           is_public, category_id, created_at)
  Asset(id, item_type_id, asset_number (unique per provider, never reused), serial, remarks,
        operating_status: normal | under_repair | lost | retired)
"""
