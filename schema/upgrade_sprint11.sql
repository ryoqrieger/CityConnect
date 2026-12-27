-- Group handover ---------------------------------------------------------
-- The notification type rule has to know the new type. This only widens the rule,
-- so every existing notification stays valid.
ALTER TABLE notification DROP CONSTRAINT IF EXISTS notification_notif_type_check;
ALTER TABLE notification ADD CONSTRAINT notification_notif_type_check
    CHECK (notif_type IN ('friend_request', 'request_accepted', 'new_mail', 'event_created', 'content_removed',
                          'report_reviewed', 'event_cancelled', 'event_reminder', 'waitlist_promoted',
                          'group_admin'));