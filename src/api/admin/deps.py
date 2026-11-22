"""Admin router dependencies (D-04): server-side admin role plus a CSRF header on writes.

Order matters: the role check runs first so an anonymous caller gets 401, not 403.
CSRF branch (11-BASELINE fact 1): the protect_mutations middleware has NOT merged, so the
X-Requested-With header is required here on top of main.csrf_origin_check.
"""
from fastapi import Depends, HTTPException, Request

from src.core.roles import require_role

CSRF_HEADER = "x-requested-with"
CSRF_HEADER_VALUE = "nfl-live"
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def admin_csrf_header(request: Request) -> None:
    """Mutating methods must carry X-Requested-With: nfl-live (cannot be set cross-site simply)."""
    if request.method.upper() in _SAFE_METHODS:
        return
    if request.headers.get(CSRF_HEADER) != CSRF_HEADER_VALUE:
        raise HTTPException(status_code=403, detail="csrf_header_required")


ADMIN_DEPENDENCIES = [Depends(require_role("admin")), Depends(admin_csrf_header)]
