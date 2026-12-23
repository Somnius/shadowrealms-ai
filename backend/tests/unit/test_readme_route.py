"""/api/readme serves the project README in a checkout and in the Docker layout."""

import ast
import logging
import os
from pathlib import Path

import pytest
from flask import Flask, jsonify

MAIN = Path(__file__).resolve().parents[2] / "main.py"


def _client(main_path):
    """Only the route from main.py: create_app() needs PostgreSQL and ChromaDB."""
    tree = ast.parse(MAIN.read_text(encoding="utf-8"))
    route = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "get_readme")
    app = Flask(__name__)
    scope = {"app": app, "os": os, "jsonify": jsonify, "logger": logging.getLogger(__name__),
             "__file__": str(main_path)}
    exec(compile(ast.Module([route], []), str(MAIN), "exec"), scope)
    return app.test_client()


@pytest.mark.parametrize("files", [
    {"README.md": "project", "backend/README.md": "developer notes"},  # checkout
    {"backend/README.md": "project"},  # Docker: mounted beside main.py, nothing above
])
def test_readme_is_the_project_one(tmp_path, files):
    (tmp_path / "backend").mkdir()
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    res = _client(tmp_path / "backend" / "main.py").get("/api/readme")
    assert res.status_code == 200
    assert res.get_data(as_text=True) == "project"


def test_missing_readme_is_an_error(tmp_path):
    assert _client(tmp_path / "backend" / "main.py").get("/api/readme").status_code == 500
