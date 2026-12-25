-- Event reminders --------------------------------------------------------
-- Remembers that an event's reminders went out, so nobody is reminded twice.
ALTER TABLE event ADD COLUMN IF NOT EXISTS reminders_sent_at TIMESTAMPTZ;

-- The notification type rule has to know the new type. This only widens the rule,
-- so every existing notification stays valid.
ALTER TABLE notification DROP CONSTRAINT IF EXISTS notification_notif_type_check;
ALTER TABLE notification ADD CONSTRAINT notification_notif_type_check
    CHECK (notif_type IN ('friend_request', 'request_accepted', 'new_mail', 'event_created', 'content_removed',
                          'report_reviewed', 'event_cancelled', 'event_reminder', 'waitlist_promoted'));

-- Event waitlist ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS event_waitlist (
    userid    INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    event_id  INT NOT NULL REFERENCES event(event_id) ON DELETE CASCADE,
    joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (userid, event_id)
);
CREATE INDEX IF NOT EXISTS event_waitlist_queue_idx ON event_waitlist (event_id, joined_at, userid);

ANALYZE;