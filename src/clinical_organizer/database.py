from importlib.resources import files
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from clinical_organizer.dps import MAX_DPS_NUMBER, InvoiceInput, IssuerProfile, dps_identifier
from clinical_organizer.gateway import Document, IssuedInvoice

MIGRATION_LOCK = 1703277001
WORKER_LOCKS = {"mock": 1703277002, "restricted": 1703277003}
PUBLIC_SUBMISSION = "id, status, dps_id, access_key, failure_code, created_at"


class Missing(Exception):
    pass


class Conflict(Exception):
    pass


def migrate(database_url: str) -> None:
    migration = files("clinical_organizer").joinpath("sql", "001_initial.sql").read_text("utf-8")
    with psycopg.connect(database_url) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK,))
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version integer PRIMARY KEY)")
        exists = conn.execute("SELECT 1 FROM schema_migrations WHERE version = 1").fetchone()
        if exists is None:
            conn.execute(migration)
            conn.execute("INSERT INTO schema_migrations (version) VALUES (1)")


def open_pool(database_url: str) -> ConnectionPool:
    pool = ConnectionPool(
        database_url,
        kwargs={"row_factory": dict_row, "connect_timeout": 5},
        min_size=1,
        max_size=5,
        timeout=5,
        open=False,
    )
    try:
        pool.open(wait=True, timeout=10)
    except BaseException:
        pool.close()
        raise
    return pool


class Store:
    def __init__(self, pool: ConnectionPool, mode: str):
        self.pool = pool
        self.mode = mode

    def ready(self) -> None:
        with self.pool.connection() as conn:
            if conn.execute("SELECT 1 FROM schema_migrations WHERE version = 1").fetchone() is None:
                raise Missing("Database migrations are pending.")

    def _issuer(self, conn, cnpj: str, *, lock: bool = False) -> dict:
        query = "SELECT * FROM issuers WHERE mode = %s AND cnpj = %s"
        row = conn.execute(query + (" FOR UPDATE" if lock else ""), (self.mode, cnpj)).fetchone()
        if row is None:
            raise Missing("Issuer not found.")
        return row

    def create_issuer(self, cnpj: str, profile: IssuerProfile) -> None:
        payload = profile.model_dump(mode="json")
        payload["simples_percentage"] = format(profile.simples_percentage, ".2f")
        with self.pool.connection() as conn:
            conn.execute(
                """INSERT INTO issuers (mode, cnpj, profile, next_dps_number)
                   VALUES (%s, %s, %s, %s) ON CONFLICT (mode, cnpj) DO NOTHING""",
                (self.mode, cnpj, Jsonb(payload), profile.first_dps_number),
            )
            if self._issuer(conn, cnpj)["profile"] != payload:
                raise Conflict("An issuer with different settings already exists.")

    def rotate_certificate(self, cnpj: str, sealed, fingerprint, expires_at) -> dict:
        with self.pool.connection() as conn:
            self._issuer(conn, cnpj, lock=True)
            conn.execute(
                "UPDATE certificates SET active = false WHERE mode = %s AND cnpj = %s AND active",
                (self.mode, cnpj),
            )
            return conn.execute(
                """INSERT INTO certificates (id, mode, cnpj, sealed, fingerprint, expires_at)
                   VALUES (%s, %s, %s, %s, %s, %s) RETURNING id, fingerprint, expires_at""",
                (uuid4(), self.mode, cnpj, sealed, fingerprint, expires_at),
            ).fetchone()

    def _certificate(self, conn, cnpj: str, certificate_id: UUID | None = None) -> dict:
        query = """SELECT id, sealed FROM certificates
                   WHERE mode = %s AND cnpj = %s AND expires_at > now() AND """
        if certificate_id is None:
            row = conn.execute(query + "active", (self.mode, cnpj)).fetchone()
        else:
            row = conn.execute(query + "id = %s", (self.mode, cnpj, certificate_id)).fetchone()
        if row is None:
            raise Conflict("A valid issuer certificate is required.")
        return row

    def certificate(self, cnpj: str, certificate_id: UUID | None = None) -> bytes:
        with self.pool.connection() as conn:
            return self._certificate(conn, cnpj, certificate_id)["sealed"]

    def enqueue(self, cnpj: str, key: str, invoice: InvoiceInput) -> dict:
        payload = invoice.model_dump(mode="json")
        payload["amount"] = format(invoice.amount, ".2f")
        with self.pool.connection() as conn:
            issuer = self._issuer(conn, cnpj, lock=True)
            existing = conn.execute(
                """SELECT id, status, dps_id, access_key, failure_code, created_at, payload
                   FROM submissions WHERE mode = %s AND cnpj = %s AND idempotency_key = %s""",
                (self.mode, cnpj, key),
            ).fetchone()
            if existing is not None:
                if existing["payload"] != payload:
                    raise Conflict("This idempotency key already has a different invoice.")
                return existing
            certificate = self._certificate(conn, cnpj)
            number = issuer["next_dps_number"]
            if number > MAX_DPS_NUMBER:
                raise Conflict("The DPS series has no numbers remaining.")
            dps_id = dps_identifier(IssuerProfile.model_validate(issuer["profile"]), cnpj, number)
            conn.execute(
                "UPDATE issuers SET next_dps_number = %s WHERE mode = %s AND cnpj = %s",
                (number + 1, self.mode, cnpj),
            )
            return conn.execute(
                """INSERT INTO submissions (
                       id, mode, cnpj, certificate_id, idempotency_key, payload, dps_number,
                       dps_id, status
                   ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'queued')
                   RETURNING """
                + PUBLIC_SUBMISSION,
                (uuid4(), self.mode, cnpj, certificate["id"], key, Jsonb(payload), number, dps_id),
            ).fetchone()

    def submission(self, cnpj: str, invoice_id: UUID) -> dict:
        with self.pool.connection() as conn:
            row = conn.execute(
                f"""SELECT {PUBLIC_SUBMISSION}, invoice_xml FROM submissions
                    WHERE mode = %s AND cnpj = %s AND id = %s""",
                (self.mode, cnpj, invoice_id),
            ).fetchone()
            if row is None:
                raise Missing("Submission not found.")
            return row

    def recover_worker(self) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                """UPDATE submissions SET status = CASE WHEN signed_dps IS NULL THEN 'queued'
                           ELSE 'needs_reconciliation' END,
                       failure_code = CASE WHEN signed_dps IS NULL THEN NULL ELSE 'interrupted' END
                   WHERE mode = %s AND status = 'processing'""",
                (self.mode,),
            )

    def claim(self) -> dict | None:
        with self.pool.connection() as conn:
            row = conn.execute(
                """UPDATE submissions SET status = 'processing'
                   WHERE id = (
                       SELECT id FROM submissions WHERE mode = %s AND status = 'queued'
                       ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED
                   ) RETURNING id, cnpj, certificate_id, payload, dps_number, dps_id""",
                (self.mode,),
            ).fetchone()
            if row is not None:
                row["profile"] = self._issuer(conn, row["cnpj"])["profile"]
            return row

    def save_signed(self, invoice_id: UUID, xml: bytes) -> bool:
        with self.pool.connection() as conn:
            result = conn.execute(
                """UPDATE submissions SET signed_dps = %s
                   WHERE id = %s AND mode = %s AND status = 'processing' AND signed_dps IS NULL""",
                (xml, invoice_id, self.mode),
            )
            return result.rowcount == 1

    def finish(
        self,
        invoice_id: UUID,
        result: IssuedInvoice | None,
        status: str,
        failure_code: str | None = None,
    ) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                """UPDATE submissions SET status = %s, access_key = %s, invoice_xml = %s,
                       failure_code = %s WHERE id = %s AND mode = %s
                       AND status IN ('processing', 'needs_reconciliation')""",
                (
                    status,
                    result.access_key if result else None,
                    result.xml if result else None,
                    failure_code,
                    invoice_id,
                    self.mode,
                ),
            )

    def sync_cursor(self, cnpj: str) -> int:
        with self.pool.connection() as conn:
            return self._issuer(conn, cnpj)["last_nsu"]

    def save_batch(self, cnpj: str, cursor: int, batch: list[Document]) -> tuple[int, int]:
        with self.pool.connection() as conn:
            actual = self._issuer(conn, cnpj, lock=True)["last_nsu"]
            if actual != cursor:
                raise Conflict("Another sync advanced the cursor. Start another sync.")
            if not batch:
                return 0, cursor
            with conn.cursor() as statement:
                statement.executemany(
                    """INSERT INTO adn_documents (mode, cnpj, nsu, kind, access_key, xml)
                       VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                    [(self.mode, cnpj, d.nsu, d.kind, d.access_key, d.xml) for d in batch],
                )
                saved = statement.rowcount
            next_nsu = max(document.nsu for document in batch)
            conn.execute(
                "UPDATE issuers SET last_nsu = %s WHERE mode = %s AND cnpj = %s",
                (next_nsu, self.mode, cnpj),
            )
            return saved, next_nsu

    def documents(self, cnpj: str, after: int, limit: int) -> list[dict]:
        with self.pool.connection() as conn:
            self._issuer(conn, cnpj)
            return conn.execute(
                """SELECT nsu, kind, access_key FROM adn_documents
                   WHERE mode = %s AND cnpj = %s AND nsu > %s ORDER BY nsu LIMIT %s""",
                (self.mode, cnpj, after, limit),
            ).fetchall()

    def document(self, cnpj: str, nsu: int) -> bytes:
        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT xml FROM adn_documents WHERE mode = %s AND cnpj = %s AND nsu = %s",
                (self.mode, cnpj, nsu),
            ).fetchone()
            if row is None:
                raise Missing("Document not found.")
            return row["xml"]
