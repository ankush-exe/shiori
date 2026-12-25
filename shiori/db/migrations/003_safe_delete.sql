-- Refuse subtree deletion. The application presents the same safe rule to users;
-- these guards also protect notes deleted through legacy SQL paths.
CREATE TRIGGER tree_node_prevent_delete_children
BEFORE DELETE ON tree_nodes WHEN EXISTS (SELECT 1 FROM tree_nodes WHERE parent_id=OLD.id) BEGIN
    SELECT RAISE(ABORT, 'Cannot delete a node that has child nodes; move or delete its children first');
END;

CREATE TRIGGER note_prevent_delete_with_children
BEFORE DELETE ON notes WHEN EXISTS (SELECT 1 FROM tree_nodes WHERE parent_id=OLD.id) BEGIN
    SELECT RAISE(ABORT, 'Cannot delete a note that has child notes; move or delete its children first');
END;
