"""DB-API connections for the two external engines used by the workbench."""

import re
import sqlite3
import ssl
from contextlib import closing
from decimal import Decimal
from typing import Literal

from cryptography.fernet import Fernet
from pydantic import BaseModel, Field, SecretStr, model_validator


class ConnectionSettings(BaseModel):
    engine: Literal["sqlite", "postgresql", "mysql"]
    host: str = Field("", max_length=253, pattern=r"^[a-zA-Z0-9.:_-]*$")
    port: int = Field(5432, ge=1, le=65535)
    database: str = Field("", max_length=64)
    username: str = Field("", max_length=128)
    password: SecretStr = SecretStr("")
    tls: bool = True

    @model_validator(mode="after")
    def validate_connection(self):
        if self.engine != "sqlite" and not (
            self.host and self.database.strip() and self.username.strip() and self.password
        ):
            raise ValueError("Missing connection parameters")
        return self


def current(directory):
    path = directory / "database.enc"
    if not path.exists():
        return ConnectionSettings(engine="sqlite")
    cipher = Fernet((directory / "settings.key").read_bytes())
    return ConnectionSettings.model_validate_json(cipher.decrypt(path.read_bytes()))


def remote(config):
    import pg8000.dbapi
    import pymysql

    options = dict(
        host=config.host,
        port=config.port,
        user=config.username,
        password=config.password.get_secret_value(),
        database=config.database,
    )
    tls = ssl.create_default_context() if config.tls else None
    try:
        if config.engine == "mysql":
            # The save waiter must see a WOPI commit made by another connection.
            raw = pymysql.connect(
                **options,
                init_command="SET SESSION TRANSACTION ISOLATION LEVEL READ COMMITTED",
                charset="utf8mb4",
                ssl=tls,
                connect_timeout=5,
                client_flag=pymysql.constants.CLIENT.FOUND_ROWS,
                read_timeout=20,
                write_timeout=20,
                local_infile=False,
            )
        else:
            raw = pg8000.dbapi.connect(**options, ssl_context=tls or False, timeout=5)
            with closing(raw.cursor()) as cursor:
                cursor.execute("SET search_path TO public")
            raw.commit()
        return Database(raw, config.engine)
    except Exception as error:
        raise sqlite3.OperationalError("Database unavailable") from error


class Row(tuple):
    def __new__(cls, names, values):
        row = super().__new__(cls, (int(v) if isinstance(v, Decimal) else v for v in values))
        row.names = names
        return row

    def keys(self):
        return self.names

    def __getitem__(self, key):
        return super().__getitem__(self.names.index(key) if isinstance(key, str) else key)


class Result:
    def __init__(self, cursor):
        self.rowcount = cursor.rowcount
        self.rows = iter(())
        if cursor.description:
            names = [col[0] for col in cursor.description]
            self.rows = iter(cursor.fetchall())
            self.names = names

    def __iter__(self):
        for values in self.rows:
            yield Row(self.names, values)

    def fetchone(self):
        return next(iter(self), None)

    def fetchmany(self, count):
        from itertools import islice

        return list(islice(self, count))

    def fetchall(self):
        return list(self)


def ddl(statement, engine):
    mysql = engine == "mysql"
    identity = "BIGINT AUTO_INCREMENT PRIMARY KEY" if mysql else "BIGSERIAL PRIMARY KEY"
    statement = statement.replace("INTEGER PRIMARY KEY AUTOINCREMENT", identity)
    statement = statement.replace("INTEGER", "BIGINT").replace("REAL", "DOUBLE PRECISION")
    if not mysql:
        return statement
    if statement.startswith(("CREATE TABLE", "ALTER TABLE")):
        # MySQL only indexes bounded strings. Keep JSON and other payloads unbounded.
        def column(match):
            name = match[1]
            if name == "object_key":
                return name + " VARCHAR(560)"
            if name in {
                "tenant",
                "id",
                "file_id",
                "client_id",
                "grant_id",
                "hash",
                "token_hash",
                "browser_hash",
                "ticket_hash",
                "original_hash",
                "current_hash",
                "address",
                "external_id",
                "kind",
                "profile_id",
            } or (name == "name" and statement.startswith("CREATE TABLE settings ")):
                return name + " VARCHAR(200)"
            return name + " LONGTEXT"

        statement = re.sub(r"(\w+) TEXT\b", column, statement)
        statement = re.sub(r"DEFAULT ('[^']*')", r"DEFAULT (\1)", statement)
        if statement.startswith("CREATE TABLE"):
            statement += " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin"
    return statement.replace(" WHERE kind='external'", "")


def sql_for(query, engine):
    mysql = engine == "mysql"
    if query.startswith("ALTER TABLE"):
        return ddl(query, engine)
    if query == "BEGIN IMMEDIATE":
        # Serialize the same read-modify-write sections as SQLite's reserved write lock.
        return "SELECT name FROM settings WHERE name='instance' FOR UPDATE"
    if query.startswith("INSERT OR REPLACE"):
        if mysql:
            query = query.replace("INSERT OR REPLACE", "REPLACE")
        else:
            table = query.split()[4]
            update = {
                "settings": "(name) DO UPDATE SET value=excluded.value",
                "storage_profiles": "(id) DO UPDATE SET config=excluded.config",
                "file_locks": (
                    "(file_id) DO UPDATE SET lock_id=excluded.lock_id, expires=excluded.expires"
                ),
            }
            query = query.replace("INSERT OR REPLACE", "INSERT") + " ON CONFLICT " + update[table]
    if query.startswith("INSERT OR IGNORE"):
        query = query.replace("INSERT OR IGNORE", "INSERT")
        if mysql:
            key = "name" if "INTO settings " in query else "object_key"
            query += f" ON DUPLICATE KEY UPDATE {key}={key}"
        else:
            query += " ON CONFLICT DO NOTHING"
    for table, column in (("request_buckets", "count"), ("admin_login_failures", "attempts")):
        if query.startswith("INSERT INTO " + table):
            if mysql:
                query = (
                    query.split(" ON CONFLICT")[0] + f" ON DUPLICATE KEY UPDATE {column}={column}+1"
                )
            else:
                query = query.replace(f"={column}+1", f"={table}.{column}+1")
    query = query.replace("MIN(expires,", "LEAST(expires,").replace(
        "LIMIT -1", "LIMIT 9223372036854775807"
    )
    query = re.sub(r"(\w+\.name) COLLATE NOCASE", r"LOWER(\1)", query)
    query = re.sub(r"substr\((\w+\.name), -5\)", r"RIGHT(\1, 5)", query)
    query = query.replace("? IS NULL OR", "COALESCE(?, '')='' OR")
    if mysql:
        query = query.replace("'.' || ?", "CONCAT('.', ?)")
    else:
        query = query.replace("'.' || ?", "'.' || CAST(? AS TEXT)")
    if mysql:
        query = query.replace("ESCAPE '\\'", "ESCAPE '\\\\'")
        query = re.sub(r"([\w.]+) LIKE \?", r"LOWER(\1) LIKE LOWER(?)", query)
    else:
        query = query.replace(" LIKE ?", " ILIKE ?")
        query = re.sub(r"AS\s+(userId|displayName|expiresAt)", r'AS "\1"', query)
    return query.replace("?", "%s")


class Database:
    def __init__(self, raw, engine):
        self.raw = raw
        self.engine = engine

    def execute(self, query, args=()):
        with closing(self.raw.cursor()) as cursor:
            sql = sql_for(query, self.engine)
            try:
                if args:
                    cursor.execute(sql, tuple(int(v) if isinstance(v, bool) else v for v in args))
                else:
                    cursor.execute(sql)
                return Result(cursor)
            except Exception as error:
                raise sqlite3.OperationalError("Database query failed") from error

    def executemany(self, query, rows):
        with closing(self.raw.cursor()) as cursor:
            cursor.executemany(sql_for(query, self.engine), rows)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_):
        if exc_type:
            self.raw.rollback()
        else:
            self.commit()

    def commit(self):
        self.raw.commit()

    def close(self):
        self.raw.close()
