CREATE EXTENSION IF NOT EXISTS vector;

CREATE TYPE department AS ENUM ('IT', 'Facilities', 'Operations');
CREATE TYPE user_role AS ENUM ('reviewer', 'controller');
CREATE TYPE clause_type AS ENUM ('rates', 'payment_terms', 'validity', 'volume_cap', 'other');
CREATE TYPE invoice_status AS ENUM
  ('extracted', 'needs_human_review', 'clean', 'flagged', 'approved', 'rejected');

CREATE TABLE users (
  id          SERIAL PRIMARY KEY,
  name        TEXT NOT NULL UNIQUE,
  role        user_role NOT NULL,
  department  department          -- NULL for controllers (all departments)
);

CREATE TABLE contracts (
  id            SERIAL PRIMARY KEY,
  contract_ref  TEXT NOT NULL UNIQUE,   -- e.g. MSA-Acme-2025
  vendor        TEXT NOT NULL,
  department    department NOT NULL,
  effective_date DATE NOT NULL,
  expiry_date   DATE NOT NULL,
  source_file   TEXT,
  terms         JSONB
);

-- Access metadata lives ON the chunk so filtering happens inside the retrieval query.
CREATE TABLE contract_chunks (
  id            SERIAL PRIMARY KEY,
  contract_id   INT NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
  contract_ref  TEXT NOT NULL,
  vendor        TEXT NOT NULL,
  department    department NOT NULL,
  clause_ref    TEXT NOT NULL,          -- e.g. "Clause 5.1"
  clause_title  TEXT NOT NULL,          -- e.g. "Rates"
  clause_type   clause_type NOT NULL,
  content       TEXT NOT NULL,
  embedding     vector(384)
);
CREATE INDEX ON contract_chunks (department, vendor);
CREATE INDEX ON contract_chunks USING hnsw (embedding vector_cosine_ops);

CREATE TABLE invoices (
  id             SERIAL PRIMARY KEY,
  invoice_number TEXT,
  vendor         TEXT,
  department     department,
  invoice_date   DATE,
  total          NUMERIC(14,2),
  status         invoice_status NOT NULL DEFAULT 'extracted',
  confidence     REAL,
  extraction     JSONB,                 -- validated structured output
  source_file    TEXT,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- one row per invoice file, so re-processing updates instead of duplicating
CREATE UNIQUE INDEX invoices_source_file_key ON invoices (source_file);

CREATE TABLE findings (
  id            SERIAL PRIMARY KEY,
  invoice_id    INT NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
  finding_type  TEXT NOT NULL,   -- wrong_rate, over_cap, expired, arithmetic, unknown_vendor
  explanation   TEXT NOT NULL,
  expected      TEXT,
  actual        TEXT,
  chunk_id      INT REFERENCES contract_chunks(id),
  citation      TEXT             -- "MSA-Acme-2025, Clause 5.1 Rates"
);

CREATE TABLE approvals (
  id             SERIAL PRIMARY KEY,
  invoice_id     INT NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
  required_role  user_role NOT NULL,
  decided_by     INT REFERENCES users(id),
  decision       TEXT CHECK (decision IN ('approved', 'rejected')),
  comment        TEXT,
  decided_at     TIMESTAMPTZ
);

-- Append-only audit trail
CREATE TABLE audit_log (
  id          BIGSERIAL PRIMARY KEY,
  ts          TIMESTAMPTZ NOT NULL DEFAULT now(),
  actor       TEXT NOT NULL,
  action      TEXT NOT NULL,
  invoice_id  INT,
  detail      JSONB
);

-- Seed users: two reviewers + a controller
INSERT INTO users (name, role, department) VALUES
  ('it_reviewer',         'reviewer',   'IT'),
  ('facilities_reviewer', 'reviewer',   'Facilities'),
  ('ops_reviewer',        'reviewer',   'Operations'),
  ('controller',          'controller', NULL);
