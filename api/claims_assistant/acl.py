"""Access control: who the user is, and what they may see.

The UserContext is built only on the server, from the X-User-Id header and
data/users.yaml. Nothing the user types and nothing the model says can change it.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import yaml
from fastapi import Header, HTTPException

from .config import settings


@dataclass(frozen=True)
class UserContext:
    user_id: str
    name: str
    branches: tuple[str, ...]
    product_lines: tuple[str, ...]
    role: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    def can_see(self, product_line: str, branch: str) -> bool:
        """A document or claim is visible if its product line is one of the user's,
        and it belongs to all branches or to one of the user's branches."""
        return product_line in self.product_lines and (branch == "ALL" or branch in self.branches)


@lru_cache(maxsize=1)
def load_users() -> dict[str, UserContext]:
    raw = yaml.safe_load(settings.users_file.read_text(encoding="utf-8"))
    users = {}
    for u in raw["users"]:
        users[u["user_id"]] = UserContext(
            user_id=u["user_id"],
            name=u["name"],
            branches=tuple(u["branches"]),
            product_lines=tuple(u["product_lines"]),
            role=u.get("role", "handler"),
        )
    return users


def get_user_by_id(user_id: str | None) -> UserContext:
    if not user_id:
        raise HTTPException(status_code=401, detail="Choose a user first (X-User-Id header missing)")
    user = load_users().get(user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="Unknown user")
    return user


def current_user(x_user_id: str | None = Header(default=None)) -> UserContext:
    """FastAPI dependency."""
    return get_user_by_id(x_user_id)


def require_admin(user: UserContext) -> None:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Only administrators can manage documents")


def scope_filter(user: UserContext, alias: str = "c") -> tuple[str, dict]:
    """SQL condition limiting rows to the user's product lines and branches.

    Returns a fragment with named parameters, for use inside a WHERE clause.
    """
    sql = f"({alias}.product_line = ANY(%(acl_products)s) AND ({alias}.branch = 'ALL' OR {alias}.branch = ANY(%(acl_branches)s)))"
    return sql, {"acl_products": list(user.product_lines), "acl_branches": list(user.branches)}
