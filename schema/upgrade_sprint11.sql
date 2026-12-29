-- Group handover ---------------------------------------------------------
-- The notification type rule has to know the new type. This only widens the rule,
-- so every existing notification stays valid.
ALTER TABLE notification DROP CONSTRAINT IF EXISTS notification_notif_type_check;
ALTER TABLE notification ADD CONSTRAINT notification_notif_type_check
    CHECK (notif_type IN ('friend_request', 'request_accepted', 'new_mail', 'event_created', 'content_removed',
                          'report_reviewed', 'event_cancelled', 'event_reminder', 'waitlist_promoted',
                          'group_admin', 'group_invite'));

-- Invitations to private groups -------------------------------------------
CREATE TABLE IF NOT EXISTS group_invite (
    group_id   INT NOT NULL REFERENCES grouptable(group_id) ON DELETE CASCADE,
    userid     INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    invited_by INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (group_id, userid),
    CHECK (userid <> invited_by)
);
CREATE INDEX IF NOT EXISTS group_invite_user_idx ON group_invite (userid);
CREATE INDEX IF NOT EXISTS group_invite_inviter_idx ON group_invite (invited_by);

-- Mail can be marked unread again ------------------------------------------
ALTER TABLE mail ADD COLUMN IF NOT EXISTS was_read BOOLEAN NOT NULL DEFAULT FALSE;