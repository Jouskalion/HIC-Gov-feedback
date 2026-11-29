"""Reading scope for cases, evaluations and tickets."""


def visible_to(user, owner_column, department_column):
    """Column names come from the calling query. Values are always parameters."""
    if user["role"] == "citizen":
        return f" WHERE {owner_column} = ?", (user["id"],)
    if user["role"] in ("window", "rectifier"):
        return f" WHERE {department_column} = ?", (user["department_id"],)
    return "", ()
