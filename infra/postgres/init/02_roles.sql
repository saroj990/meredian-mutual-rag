-- The application connects as `meridian_app`, which can read and write its tables
-- but can only INSERT and SELECT on `audit`: no UPDATE, DELETE or TRUNCATE.
-- The password is for local use only.

CREATE ROLE meridian_app LOGIN PASSWORD 'meridian_app_local';

GRANT USAGE ON SCHEMA public TO meridian_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON
    documents, chunks, ingest_jobs, ingest_items, conversations, messages, summary_cache
    TO meridian_app;
GRANT SELECT, INSERT ON audit TO meridian_app;
GRANT USAGE ON SEQUENCE audit_audit_id_seq TO meridian_app;
