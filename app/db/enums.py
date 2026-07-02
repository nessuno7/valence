from enum import StrEnum

class Dialect(StrEnum):
    POSTGRESQL = "postgresql"
    MYSQL      = "mysql"
    MSSQL      = "mssql"
    SQLITE     = "sqlite"

    @property
    def driver(self) -> str:                     # deployment detail, code-owned
        # All SYNC drivers: the binding resolver builds a sync Engine (create_engine)
        # and node_runner runs DB nodes in a thread. asyncpg would need
        # create_async_engine and an async node — keep the whole allowlist sync so one
        # code path serves every dialect. Ship the matching driver in the worker image.
        return {
            Dialect.POSTGRESQL: "psycopg2",
            Dialect.MYSQL:      "pymysql",
            Dialect.MSSQL:      "pyodbc",
            Dialect.SQLITE:     "",
        }[self]

    @property
    def sqlalchemy_name(self) -> str:            # what URL.create() wants
        return f"{self}+{self.driver}" if self.driver else str(self)