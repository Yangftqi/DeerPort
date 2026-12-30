"""SQLite engine, WAL/FTS5 initialization, session factory, and schema seeding."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from deerport.config import Settings
from deerport.domain.builtin_schemas import BUILTIN_NODE_TYPE_SCHEMAS
from deerport.domain.schema_validator import flatten_properties_to_text
from deerport.infra.models import Base, Node, NodeTypeSchema


def create_sqlite_engine(settings: Settings) -> Engine:
    """Create a SQLAlchemy engine tuned for local SQLite concurrency."""
    settings.ensure_directories()
    engine = create_engine(
        settings.sqlalchemy_database_url(),
        connect_args={"check_same_thread": False, "timeout": 15},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _configure_sqlite_pragmas(dbapi_conn: Any, _record: Any) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.execute("PRAGMA busy_timeout=5000;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.close()

    return engine


def ensure_fts_table(engine: Engine) -> None:
    """Create the FTS5 virtual table for full-text node search if missing."""
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS nodes_fts USING fts5(
                    node_id UNINDEXED,
                    title,
                    summary,
                    markdown_body,
                    properties_text,
                    tokenize='unicode61'
                );
                """
            )
        )


def sync_node_fts(session: Session, node: Node) -> None:
    """Upsert a single node row into the FTS5 index inside the active transaction."""
    props_text = flatten_properties_to_text(node.properties_json or {})
    session.execute(
        text("DELETE FROM nodes_fts WHERE node_id = :nid"),
        {"nid": node.id},
    )
    session.execute(
        text(
            """
            INSERT INTO nodes_fts(node_id, title, summary, markdown_body, properties_text)
            VALUES (:nid, :title, :summary, :body, :props)
            """
        ),
        {
            "nid": node.id,
            "title": node.title or "",
            "summary": node.summary or "",
            "body": node.markdown_body or "",
            "props": props_text,
        },
    )


def delete_node_fts(session: Session, node_id: str) -> None:
    """Remove a node from the FTS5 index."""
    session.execute(text("DELETE FROM nodes_fts WHERE node_id = :nid"), {"nid": node_id})


class Database:
    """Encapsulates engine, sessionmaker, initialization, and seeding."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.engine = create_sqlite_engine(settings)
        self.session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
            class_=Session,
        )

    def init_schema(self) -> None:
        """Create tables if not already migrated, ensure FTS5, and seed builtins."""
        Base.metadata.create_all(self.engine)
        ensure_fts_table(self.engine)
        self.seed_builtin_schemas()

    def seed_builtin_schemas(self) -> None:
        with self.session() as session:
            for item in BUILTIN_NODE_TYPE_SCHEMAS:
                existing = session.get(NodeTypeSchema, item["type_key"])
                if existing is None:
                    session.add(NodeTypeSchema(**item))
            session.commit()

    @contextmanager
    def session(self) -> Generator[Session, None, None]:
        db = self.session_factory()
        try:
            yield db
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def dispose(self) -> None:
        self.engine.dispose()
