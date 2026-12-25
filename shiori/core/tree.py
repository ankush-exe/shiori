"""Workspace and hierarchy operations backed by SQLite tree nodes."""

from __future__ import annotations

import json
import uuid
from shiori.db.database import Database, get_database, utc_now
from shiori.models import TreeNode, Workspace


def _id(conn) -> str:
    value = uuid.uuid4().hex[:12]
    while conn.execute("SELECT 1 FROM tree_nodes WHERE id=?", (value,)).fetchone():
        value = uuid.uuid4().hex[:12]
    return value


def list_nodes(*, db: Database | None = None, workspace_id: str = "default") -> list[TreeNode]:
    db = db or get_database()
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id,workspace_id,parent_id,kind,title,sort_order,created_at,updated_at,metadata "
            "FROM tree_nodes WHERE workspace_id=? ORDER BY sort_order,title COLLATE NOCASE,id",
            (workspace_id,),
        ).fetchall()
    return [_tree_node(row) for row in rows]


def _tree_node(row) -> TreeNode:
    value = json.loads(row["metadata"]) if row["metadata"] else None
    return TreeNode(row["id"], row["workspace_id"], row["parent_id"], row["kind"], row["title"], row["sort_order"], row["created_at"], row["updated_at"], value)


def get_node(node_id: str, *, db: Database | None = None) -> TreeNode:
    db = db or get_database()
    with db.connect() as conn:
        row = conn.execute(
            "SELECT id,workspace_id,parent_id,kind,title,sort_order,created_at,updated_at,metadata FROM tree_nodes WHERE id=?",
            (node_id,),
        ).fetchone()
    if row is None:
        raise ValueError(f"No node found with ID '{node_id}'.")
    return _tree_node(row)


def list_workspaces(*, db: Database | None = None) -> list[Workspace]:
    db = db or get_database()
    with db.connect() as conn:
        rows = conn.execute("SELECT id,name,created_at,updated_at FROM workspaces ORDER BY name COLLATE NOCASE").fetchall()
    return [Workspace(*tuple(row)) for row in rows]


def create_workspace(name: str, *, db: Database | None = None) -> Workspace:
    name = name.strip()
    if not name:
        raise ValueError("A workspace name cannot be empty.")
    db = db or get_database()
    now = utc_now()
    with db.transaction() as conn:
        workspace_id = uuid.uuid4().hex[:12]
        while conn.execute("SELECT 1 FROM workspaces WHERE id=?", (workspace_id,)).fetchone():
            workspace_id = uuid.uuid4().hex[:12]
        conn.execute("INSERT INTO workspaces(id,name,created_at,updated_at) VALUES(?,?,?,?)", (workspace_id, name, now, now))
    return Workspace(workspace_id, name, now, now)


def create_folder(title: str, *, parent_id: str | None = None, workspace_id: str = "default", metadata: dict | None = None, db: Database | None = None) -> TreeNode:
    title = title.strip()
    if not title:
        raise ValueError("A folder title cannot be empty.")
    if metadata is not None and not isinstance(metadata, dict):
        raise ValueError("Folder metadata must be a JSON object or None.")
    db = db or get_database()
    now = utc_now()
    encoded = json.dumps(metadata, ensure_ascii=False, separators=(",", ":")) if metadata is not None else None
    with db.transaction() as conn:
        if not conn.execute("SELECT 1 FROM workspaces WHERE id=?", (workspace_id,)).fetchone():
            raise ValueError(f"No workspace found with ID '{workspace_id}'.")
        if parent_id is not None:
            parent = conn.execute("SELECT kind,workspace_id FROM tree_nodes WHERE id=?", (parent_id,)).fetchone()
            if parent is None:
                raise ValueError(f"No parent node found with ID '{parent_id}'.")
            if parent[0] != "folder":
                raise ValueError("Folders can only be placed inside folders.")
            if parent[1] != workspace_id:
                raise ValueError("Nodes cannot be created in a different workspace.")
        node_id = _id(conn)
        order = conn.execute("SELECT COALESCE(MAX(sort_order),-1)+1 FROM tree_nodes WHERE workspace_id=? AND parent_id IS ?", (workspace_id, parent_id)).fetchone()[0]
        conn.execute(
            "INSERT INTO tree_nodes(id,workspace_id,parent_id,kind,title,sort_order,metadata,created_at,updated_at) VALUES(?,?,?,'folder',?,?,?,?,?)",
            (node_id, workspace_id, parent_id, title, order, encoded, now, now),
        )
    return get_node(node_id, db=db)


def rename_node(node_id: str, title: str, *, db: Database | None = None) -> TreeNode:
    title = title.strip()
    if not title:
        raise ValueError("A node title cannot be empty.")
    db = db or get_database()
    with db.transaction() as conn:
        if not conn.execute("SELECT 1 FROM tree_nodes WHERE id=?", (node_id,)).fetchone():
            raise ValueError(f"No node found with ID '{node_id}'.")
        conn.execute("UPDATE tree_nodes SET title=?,updated_at=? WHERE id=?", (title, utc_now(), node_id))
    return get_node(node_id, db=db)


def set_metadata(node_id: str, metadata: dict | None, *, db: Database | None = None) -> TreeNode:
    if metadata is not None and not isinstance(metadata, dict):
        raise ValueError("Node metadata must be a JSON object or None.")
    encoded = json.dumps(metadata, ensure_ascii=False, separators=(",", ":")) if metadata is not None else None
    db = db or get_database()
    with db.transaction() as conn:
        now = utc_now()
        cursor = conn.execute("UPDATE tree_nodes SET metadata=?,updated_at=? WHERE id=?", (encoded, now, node_id))
        if not cursor.rowcount:
            raise ValueError(f"No node found with ID '{node_id}'.")
        conn.execute("UPDATE notes SET updated_at=? WHERE id=?", (now, node_id))
    return get_node(node_id, db=db)


def move_node(node_id: str, parent_id: str | None, *, db: Database | None = None) -> TreeNode:
    """Move a node within its workspace, rejecting incompatible parents and cycles."""
    db = db or get_database()
    with db.transaction() as conn:
        node = conn.execute("SELECT workspace_id,kind FROM tree_nodes WHERE id=?", (node_id,)).fetchone()
        if node is None:
            raise ValueError(f"No node found with ID '{node_id}'.")
        if parent_id is not None:
            parent = conn.execute("SELECT workspace_id,kind FROM tree_nodes WHERE id=?", (parent_id,)).fetchone()
            if parent is None:
                raise ValueError(f"No parent node found with ID '{parent_id}'.")
            if parent[0] != node[0]:
                raise ValueError("Nodes cannot be moved between workspaces.")
            if node[1] == "folder" and parent[1] != "folder":
                raise ValueError("Folders can only be placed inside folders.")
        order = conn.execute("SELECT COALESCE(MAX(sort_order),-1)+1 FROM tree_nodes WHERE workspace_id=? AND parent_id IS ?", (node[0], parent_id)).fetchone()[0]
        try:
            conn.execute("UPDATE tree_nodes SET parent_id=?,sort_order=?,updated_at=? WHERE id=?", (parent_id, order, utc_now(), node_id))
        except Exception as exc:
            if "descendant" in str(exc).lower() or "self" in str(exc).lower():
                raise ValueError("A node cannot be moved into itself or one of its descendants.") from exc
            raise
    return get_node(node_id, db=db)


def reorder_node(node_id: str, direction: int, *, db: Database | None = None) -> TreeNode:
    if direction not in (-1, 1):
        raise ValueError("Direction must be -1 or 1.")
    db = db or get_database()
    with db.transaction() as conn:
        current = conn.execute("SELECT workspace_id,parent_id,sort_order FROM tree_nodes WHERE id=?", (node_id,)).fetchone()
        if current is None:
            raise ValueError(f"No node found with ID '{node_id}'.")
        comparator = "<" if direction < 0 else ">"
        ordering = "DESC" if direction < 0 else "ASC"
        peer = conn.execute(
            f"SELECT id,sort_order FROM tree_nodes WHERE workspace_id=? AND parent_id IS ? AND sort_order {comparator} ? ORDER BY sort_order {ordering},title COLLATE NOCASE {ordering} LIMIT 1",
            (current[0], current[1], current[2]),
        ).fetchone()
        if peer:
            conn.execute("UPDATE tree_nodes SET sort_order=? WHERE id=?", (peer[1], node_id))
            conn.execute("UPDATE tree_nodes SET sort_order=? WHERE id=?", (current[2], peer[0]))
    return get_node(node_id, db=db)


def delete_node(node_id: str, *, db: Database | None = None) -> None:
    """Delete a leaf node. Parents must be emptied explicitly to protect children."""
    db = db or get_database()
    with db.transaction() as conn:
        if not conn.execute("SELECT 1 FROM tree_nodes WHERE id=?", (node_id,)).fetchone():
            raise ValueError(f"No node found with ID '{node_id}'.")
        if conn.execute("SELECT 1 FROM tree_nodes WHERE parent_id=? LIMIT 1", (node_id,)).fetchone():
            raise ValueError("This item has child items. Move or delete its children first.")
        cursor = conn.execute("DELETE FROM tree_nodes WHERE id=?", (node_id,))
        conn.execute("DELETE FROM tags WHERE NOT EXISTS (SELECT 1 FROM note_tags WHERE tag_id=tags.id)")


def node_path(node_id: str, *, db: Database | None = None) -> str:
    db = db or get_database()
    with db.connect() as conn:
        rows = conn.execute(
            "WITH RECURSIVE ancestors(id,parent_id,title,workspace_id,depth) AS ("
            "SELECT id,parent_id,title,workspace_id,0 FROM tree_nodes WHERE id=? UNION ALL "
            "SELECT n.id,n.parent_id,n.title,n.workspace_id,a.depth+1 FROM tree_nodes n JOIN ancestors a ON n.id=a.parent_id) "
            "SELECT a.title,w.name FROM ancestors a JOIN workspaces w ON w.id=a.workspace_id ORDER BY a.depth DESC",
            (node_id,),
        ).fetchall()
    if not rows:
        raise ValueError(f"No node found with ID '{node_id}'.")
    return " / ".join([rows[0][1], *(row[0] for row in rows)])


def descendants(node_id: str, *, db: Database | None = None) -> list[TreeNode]:
    db = db or get_database()
    node = get_node(node_id, db=db)
    with db.connect() as conn:
        ids = [row[0] for row in conn.execute(
            "WITH RECURSIVE subtree(id) AS (SELECT id FROM tree_nodes WHERE id=? UNION ALL "
            "SELECT n.id FROM tree_nodes n JOIN subtree s ON n.parent_id=s.id) SELECT id FROM subtree",
            (node_id,),
        )]
    nodes = {item.id: item for item in list_nodes(db=db, workspace_id=node.workspace_id)}
    return [nodes[item] for item in ids if item in nodes]
