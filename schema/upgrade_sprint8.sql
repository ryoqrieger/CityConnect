-- 1. Rate limiting
CREATE TABLE IF NOT EXISTS rate_limit (
    limit_key  VARCHAR(80)  PRIMARY KEY,
    hits       INT          NOT NULL,
    expires_at TIMESTAMPTZ  NOT NULL
);
CREATE INDEX IF NOT EXISTS rate_limit_expires_idx ON rate_limit (expires_at);

-- 2. Fast "contains" search (ILIKE '%text%')
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- 3. Indexes
CREATE INDEX IF NOT EXISTS users_username_trgm_idx ON users USING gin (username gin_trgm_ops);
CREATE INDEX IF NOT EXISTS users_email_trgm_idx    ON users USING gin (email gin_trgm_ops);
CREATE INDEX IF NOT EXISTS users_created_idx       ON users (created_at DESC, userid DESC);
CREATE INDEX IF NOT EXISTS grouppost_time_idx      ON grouppost (post_time DESC, post_id DESC);
CREATE INDEX IF NOT EXISTS groupcomment_time_idx   ON groupcomment (comment_time DESC, comment_id DESC);
CREATE INDEX IF NOT EXISTS user_rating_created_idx ON user_rating (created_at DESC, rater_id, ratee_id);

ANALYZE;