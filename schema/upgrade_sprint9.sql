-- Chunk 1: reports ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS report (
    report_id       SERIAL PRIMARY KEY,
    reporter_id     INT REFERENCES users(userid) ON DELETE SET NULL,
    reporter_name   VARCHAR(50)  NOT NULL,                -- kept even if the account is deleted later
    target_type     VARCHAR(10)  NOT NULL
                    CHECK (target_type IN ('user', 'post', 'comment', 'group', 'event')),
    target_id       INT          NOT NULL,                -- no foreign key: the target may be deleted later
    target_label    VARCHAR(150) NOT NULL DEFAULT '',     -- snapshot of what was reported ...
    target_excerpt  VARCHAR(300) NOT NULL DEFAULT '',     -- ... and its text, so admins still see it after a delete
    reported_user_id INT REFERENCES users(userid) ON DELETE SET NULL,   -- the person responsible for it
    reported_name   VARCHAR(50)  NOT NULL DEFAULT '',
    reason          VARCHAR(15)  NOT NULL
                    CHECK (reason IN ('spam', 'harassment', 'inappropriate', 'other')),
    details         VARCHAR(500) NOT NULL DEFAULT '',
    status          VARCHAR(10)  NOT NULL DEFAULT 'open'
                    CHECK (status IN ('open', 'resolved', 'dismissed')),
    reviewed_by     INT REFERENCES users(userid) ON DELETE SET NULL,
    reviewed_name   VARCHAR(50)  NOT NULL DEFAULT '',
    admin_note      VARCHAR(200) NOT NULL DEFAULT '',
    reviewed_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
-- one open report per person per thing: a second click cannot pile up duplicates
CREATE UNIQUE INDEX IF NOT EXISTS report_one_open_idx ON report (reporter_id, target_type, target_id) WHERE status = 'open';
CREATE INDEX IF NOT EXISTS report_queue_idx  ON report (status, created_at, report_id);     -- the admin queue
CREATE INDEX IF NOT EXISTS report_target_idx ON report (target_type, target_id);            -- reports about the same thing

-- Reports tell the reporter when an admin has looked at them. The list of allowed
-- notification types has to know the new one. This only widens the rule, so every
-- existing notification stays valid.
ALTER TABLE notification DROP CONSTRAINT IF EXISTS notification_notif_type_check;
ALTER TABLE notification ADD CONSTRAINT notification_notif_type_check
    CHECK (notif_type IN ('friend_request', 'request_accepted', 'new_mail', 'event_created', 'content_removed',
                          'report_reviewed'));

ANALYZE;