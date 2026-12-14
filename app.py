import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
DATABASE = DATA_DIR / "items.db"
HOST = "0.0.0.0"
PORT = 8000


def connect_db():
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_database():
    with connect_db() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )


def current_time():
    return datetime.now(timezone.utc).isoformat()


class RequestHandler(BaseHTTPRequestHandler):
    def send_json(self, status_code, data):
        response = json.dumps(data, indent=2).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def read_json(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ValueError("Invalid Content-Length header")

        if length <= 0:
            raise ValueError("Request body must contain JSON")

        raw_body = self.rfile.read(length)
        try:
            data = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("Request body must be valid JSON")

        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")

        return data

    def get_item_id(self):
        parsed = urlparse(self.path)
        parts = parsed.path.strip("/").split("/")

        if len(parts) == 2 and parts[0] == "items":
            try:
                return int(parts[1])
            except ValueError:
                return None
        return None

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            try:
                page = (BASE_DIR / "index.html").read_bytes()
            except FileNotFoundError:
                self.send_json(404, {"error": "index.html not found"})
                return

            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)
            return

        if parsed.path == "/items":
            query = parse_qs(parsed.query)
            limit = 100
            if "limit" in query:
                try:
                    limit = max(1, min(int(query["limit"][0]), 500))
                except (ValueError, IndexError):
                    self.send_json(400, {"error": "limit must be a number"})
                    return

            with connect_db() as connection:
                rows = connection.execute(
                    "SELECT * FROM items ORDER BY id DESC LIMIT ?",
                    (limit,)
                ).fetchall()

            self.send_json(200, {"items": [dict(row) for row in rows]})
            return

        item_id = self.get_item_id()
        if item_id is not None:
            with connect_db() as connection:
                row = connection.execute(
                    "SELECT * FROM items WHERE id = ?",
                    (item_id,)
                ).fetchone()

            if row is None:
                self.send_json(404, {"error": "Item not found"})
            else:
                self.send_json(200, {"item": dict(row)})
            return

        self.send_json(404, {"error": "Route not found"})

    def do_POST(self):
        if urlparse(self.path).path != "/items":
            self.send_json(404, {"error": "Route not found"})
            return

        try:
            data = self.read_json()
        except ValueError as error:
            self.send_json(400, {"error": str(error)})
            return

        name = data.get("name")
        description = data.get("description", "")

        if not isinstance(name, str) or not name.strip():
            self.send_json(400, {"error": "name is required and must be text"})
            return
        if not isinstance(description, str):
            self.send_json(400, {"error": "description must be text"})
            return

        now = current_time()
        with connect_db() as connection:
            cursor = connection.execute(
                """
                INSERT INTO items (name, description, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (name.strip(), description, now, now)
            )
            item_id = cursor.lastrowid
            row = connection.execute(
                "SELECT * FROM items WHERE id = ?",
                (item_id,)
            ).fetchone()

        self.send_json(201, {"item": dict(row)})

    def do_PUT(self):
        item_id = self.get_item_id()
        if item_id is None:
            self.send_json(404, {"error": "Use PUT /items/<id>"})
            return

        try:
            data = self.read_json()
        except ValueError as error:
            self.send_json(400, {"error": str(error)})
            return

        name = data.get("name")
        description = data.get("description", "")

        if not isinstance(name, str) or not name.strip():
            self.send_json(400, {"error": "name is required and must be text"})
            return
        if not isinstance(description, str):
            self.send_json(400, {"error": "description must be text"})
            return

        with connect_db() as connection:
            existing = connection.execute(
                "SELECT created_at FROM items WHERE id = ?",
                (item_id,)
            ).fetchone()

            if existing is None:
                self.send_json(404, {"error": "Item not found"})
                return

            connection.execute(
                """
                UPDATE items
                SET name = ?, description = ?, updated_at = ?
                WHERE id = ?
                """,
                (name.strip(), description, current_time(), item_id)
            )
            row = connection.execute(
                "SELECT * FROM items WHERE id = ?",
                (item_id,)
            ).fetchone()

        self.send_json(200, {"item": dict(row)})

    def do_PATCH(self):
        item_id = self.get_item_id()
        if item_id is None:
            self.send_json(404, {"error": "Use PATCH /items/<id>"})
            return

        try:
            data = self.read_json()
        except ValueError as error:
            self.send_json(400, {"error": str(error)})
            return

        allowed_fields = {"name", "description"}
        if not data or not set(data).issubset(allowed_fields):
            self.send_json(400, {
                "error": "Provide name and/or description only"
            })
            return

        with connect_db() as connection:
            row = connection.execute(
                "SELECT * FROM items WHERE id = ?",
                (item_id,)
            ).fetchone()

            if row is None:
                self.send_json(404, {"error": "Item not found"})
                return

            name = data.get("name", row["name"])
            description = data.get("description", row["description"])

            if not isinstance(name, str) or not name.strip():
                self.send_json(400, {"error": "name must be non-empty text"})
                return
            if not isinstance(description, str):
                self.send_json(400, {"error": "description must be text"})
                return

            connection.execute(
                """
                UPDATE items
                SET name = ?, description = ?, updated_at = ?
                WHERE id = ?
                """,
                (name.strip(), description, current_time(), item_id)
            )
            updated = connection.execute(
                "SELECT * FROM items WHERE id = ?",
                (item_id,)
            ).fetchone()

        self.send_json(200, {"item": dict(updated)})

    def do_DELETE(self):
        item_id = self.get_item_id()
        if item_id is None:
            self.send_json(404, {"error": "Use DELETE /items/<id>"})
            return

        with connect_db() as connection:
            cursor = connection.execute(
                "DELETE FROM items WHERE id = ?",
                (item_id,)
            )

        if cursor.rowcount == 0:
            self.send_json(404, {"error": "Item not found"})
        else:
            self.send_json(200, {
                "message": "Item deleted",
                "id": item_id
            })

    def log_message(self, format_string, *args):
        print(f"{self.address_string()} - {format_string % args}")


if __name__ == "__main__":
    initialize_database()
    server = ThreadingHTTPServer((HOST, PORT), RequestHandler)
    print(f"Server running at http://{HOST}:{PORT}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server...")
    finally:
        server.server_close()
