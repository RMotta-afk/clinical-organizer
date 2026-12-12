CREATE TABLE issuers (
    mode text NOT NULL,
    cnpj text NOT NULL,
    profile jsonb NOT NULL,
    next_dps_number bigint NOT NULL CHECK (next_dps_number > 0),
    last_nsu bigint NOT NULL DEFAULT 0 CHECK (last_nsu >= 0),
    PRIMARY KEY (mode, cnpj)
);

CREATE TABLE certificates (
    id uuid PRIMARY KEY,
    mode text NOT NULL,
    cnpj text NOT NULL,
    sealed bytea NOT NULL,
    fingerprint text NOT NULL,
    expires_at timestamptz NOT NULL,
    active boolean NOT NULL DEFAULT true,
    FOREIGN KEY (mode, cnpj) REFERENCES issuers (mode, cnpj)
);

CREATE UNIQUE INDEX one_active_certificate ON certificates (mode, cnpj) WHERE active;

CREATE TABLE submissions (
    id uuid PRIMARY KEY,
    mode text NOT NULL,
    cnpj text NOT NULL,
    certificate_id uuid NOT NULL REFERENCES certificates (id),
    idempotency_key text NOT NULL,
    payload jsonb NOT NULL,
    dps_number bigint NOT NULL,
    dps_id text NOT NULL,
    status text NOT NULL CHECK (
        status IN ('queued', 'processing', 'issued', 'rejected', 'needs_reconciliation')
    ),
    signed_dps bytea,
    access_key text,
    invoice_xml bytea,
    failure_code text,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (mode, cnpj) REFERENCES issuers (mode, cnpj),
    UNIQUE (mode, cnpj, idempotency_key),
    UNIQUE (mode, dps_id)
);

CREATE INDEX queued_submissions ON submissions (mode, created_at, id) WHERE status = 'queued';

CREATE TABLE adn_documents (
    mode text NOT NULL,
    cnpj text NOT NULL,
    nsu bigint NOT NULL CHECK (nsu > 0),
    kind text NOT NULL,
    access_key text NOT NULL,
    xml bytea NOT NULL,
    FOREIGN KEY (mode, cnpj) REFERENCES issuers (mode, cnpj),
    PRIMARY KEY (mode, cnpj, nsu)
);
