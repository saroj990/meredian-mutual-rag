-- The application connects as `sbilife_app`, which can read and write its tables
-- but can only INSERT and SELECT on `audit`: no UPDATE, DELETE or TRUNCATE.
-- The password is for local use only.

CREATE ROLE sbilife_app LOGIN PASSWORD 'sbilife_app_local';

GRANT USAGE ON SCHEMA public TO sbilife_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON
    documents, chunks, ingest_jobs, ingest_items, conversations, messages, summary_cache
    TO sbilife_app;
GRANT SELECT, INSERT ON audit TO sbilife_app;
GRANT USAGE ON SEQUENCE audit_audit_id_seq TO sbilife_app;
