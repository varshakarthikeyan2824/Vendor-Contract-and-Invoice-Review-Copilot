"""Who is asking, and which departments may they see."""

from dataclasses import dataclass

from psycopg import Connection


@dataclass(frozen=True)
class User:
    name: str
    role: str  # 'reviewer' or 'controller'
    department: str | None  # controllers have no single department
    id: int | None = None


def get_user(conn: Connection, name: str) -> User:
    row = conn.execute(
        "SELECT id, name, role, department FROM users WHERE name = %s", (name,)
    ).fetchone()
    if row is None:
        raise PermissionError(f"Unknown user: {name}")
    return User(name=row["name"], role=row["role"], department=row["department"], id=row["id"])


def visible_department(user: User) -> str | None:
    """The one department this user may see, or None meaning all (controllers only).

    Fails closed: a reviewer with no department sees nothing, instead of everything.
    """
    if user.role == "controller":
        return None
    if user.department is None:
        raise PermissionError(f"Reviewer {user.name} has no department assigned")
    return user.department
