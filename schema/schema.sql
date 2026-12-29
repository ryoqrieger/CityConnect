DROP TABLE IF EXISTS
    event_waitlist, email_change, user_block, report, rate_limit, admin_log, notification, user_rating, event_participation, event,
    groupcomment, grouppost, group_invite, user_group, group_interest, grouptable,
    mail, friendrequest, friendship, user_interest, interest,
    users, neighborhood, city
CASCADE;

-- Makes "contains" searches (ILIKE '%text%') fast. Part of PostgreSQL, free on Neon.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ------------------------------------------------------------
-- Locations
-- ------------------------------------------------------------
CREATE TABLE city (
    city_code  INT PRIMARY KEY,
    city_name  VARCHAR(50) NOT NULL,
    country    VARCHAR(50) NOT NULL
);

CREATE TABLE neighborhood (
    postal_code INT PRIMARY KEY,
    area_name   VARCHAR(100) NOT NULL,
    city_code   INT NOT NULL REFERENCES city(city_code),
    -- lets other tables prove that a neighborhood belongs to the chosen city
    UNIQUE (postal_code, city_code)
);

-- ------------------------------------------------------------
-- Users
-- ------------------------------------------------------------
CREATE TABLE users (
    userid        SERIAL PRIMARY KEY,
    username      VARCHAR(50)  NOT NULL,
    email         VARCHAR(100) NOT NULL,
    gender        VARCHAR(10)  CHECK (gender IN ('Male', 'Female', 'Other')),
    password      VARCHAR(255) NOT NULL,                 -- PBKDF2 hash, never plain text
    city_code     INT,
    postal_code   INT,
    bio           TEXT         NOT NULL DEFAULT '',
    avatar_data   BYTEA,                                 -- resized image stored here (Vercel has no writable disk)
    avatar_mime   VARCHAR(30),
    is_admin      BOOLEAN      NOT NULL DEFAULT FALSE,
    is_restricted BOOLEAN      NOT NULL DEFAULT FALSE,
    -- privacy settings (the defaults keep the site behaving as before)
    profile_visibility VARCHAR(10) NOT NULL DEFAULT 'everyone' CHECK (profile_visibility IN ('everyone', 'friends')),
    mail_from     VARCHAR(10)  NOT NULL DEFAULT 'friends'  CHECK (mail_from IN ('friends', 'nobody')),
    searchable    BOOLEAN      NOT NULL DEFAULT TRUE,        -- listed in search and Find People
    session_epoch INT          NOT NULL DEFAULT 0,           -- raised by "sign out everywhere": ends every session at once
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    FOREIGN KEY (city_code) REFERENCES city(city_code),
    -- the neighborhood must belong to the selected city
    FOREIGN KEY (postal_code, city_code) REFERENCES neighborhood(postal_code, city_code)
);
-- usernames and emails are unique regardless of upper/lower case
CREATE UNIQUE INDEX users_username_lower_uq ON users (LOWER(username));
CREATE UNIQUE INDEX users_email_lower_uq    ON users (LOWER(email));
CREATE INDEX users_city_idx         ON users (city_code);
CREATE INDEX users_neighborhood_idx ON users (postal_code);
CREATE INDEX users_username_trgm_idx ON users USING gin (username gin_trgm_ops);   -- search by part of a name
CREATE INDEX users_email_trgm_idx    ON users USING gin (email gin_trgm_ops);      -- admin user search
CREATE INDEX users_created_idx       ON users (created_at DESC, userid DESC);      -- newest users, sign-up chart

-- ------------------------------------------------------------
-- Interests
-- ------------------------------------------------------------
CREATE TABLE interest (
    interest_id   SERIAL PRIMARY KEY,
    interest_name VARCHAR(100) NOT NULL,
    category      VARCHAR(50)  NOT NULL
);
CREATE UNIQUE INDEX interest_name_lower_uq ON interest (LOWER(interest_name));

CREATE TABLE user_interest (
    userid      INT NOT NULL REFERENCES users(userid)         ON DELETE CASCADE,
    interest_id INT NOT NULL REFERENCES interest(interest_id) ON DELETE CASCADE,
    PRIMARY KEY (userid, interest_id)
);
CREATE INDEX user_interest_interest_idx ON user_interest (interest_id);

-- ------------------------------------------------------------
-- Friends
-- ------------------------------------------------------------
-- Each friendship is stored ONCE, with the smaller user id first, so
-- "are A and B friends?" never has to deal with duplicate rows.
CREATE TABLE friendship (
    user1_id   INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    user2_id   INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user1_id, user2_id),
    CHECK (user1_id < user2_id)
);
CREATE INDEX friendship_user2_idx ON friendship (user2_id);

CREATE TABLE friendrequest (
    request_id   SERIAL PRIMARY KEY,
    sender_id    INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    receiver_id  INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    status       VARCHAR(20) NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'accepted', 'declined')),
    request_time TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (sender_id <> receiver_id)                     -- you cannot befriend yourself
);
-- at most ONE pending request between two people, in either direction
CREATE UNIQUE INDEX friendrequest_one_pending_uq
    ON friendrequest (LEAST(sender_id, receiver_id), GREATEST(sender_id, receiver_id))
    WHERE status = 'pending';
CREATE INDEX friendrequest_receiver_idx ON friendrequest (receiver_id, status);
CREATE INDEX friendrequest_sender_idx   ON friendrequest (sender_id, status);

-- ------------------------------------------------------------
-- Mail
-- ------------------------------------------------------------
CREATE TABLE mail (
    mail_id           SERIAL PRIMARY KEY,
    sender_id         INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    receiver_id       INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    subject           VARCHAR(150) NOT NULL CHECK (BTRIM(subject) <> ''),
    body              TEXT NOT NULL CHECK (BTRIM(body) <> ''),
    sent_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_read           BOOLEAN NOT NULL DEFAULT FALSE,
    was_read          BOOLEAN NOT NULL DEFAULT FALSE,   -- read once, then marked unread again
    -- Each person has their own copy of the folders: moving a mail to the bin
    -- (binned_at) or deleting it forever (purged) never touches the other person's copy.
    sender_binned_at   TIMESTAMPTZ,
    receiver_binned_at TIMESTAMPTZ,
    sender_purged      BOOLEAN NOT NULL DEFAULT FALSE,
    receiver_purged    BOOLEAN NOT NULL DEFAULT FALSE,
    CHECK (sender_id <> receiver_id)
);
CREATE INDEX mail_receiver_idx ON mail (receiver_id, sent_at DESC, mail_id DESC);
CREATE INDEX mail_sender_idx   ON mail (sender_id, sent_at DESC, mail_id DESC);
CREATE INDEX mail_unread_idx   ON mail (receiver_id)
    WHERE NOT is_read AND receiver_binned_at IS NULL AND NOT receiver_purged;

-- ------------------------------------------------------------
-- Groups
-- ------------------------------------------------------------
CREATE TABLE grouptable (
    group_id    SERIAL PRIMARY KEY,
    group_name  VARCHAR(100) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_by  INT REFERENCES users(userid) ON DELETE SET NULL,
    is_private  BOOLEAN NOT NULL DEFAULT FALSE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE group_interest (
    group_id    INT NOT NULL REFERENCES grouptable(group_id) ON DELETE CASCADE,
    interest_id INT NOT NULL REFERENCES interest(interest_id) ON DELETE CASCADE,
    PRIMARY KEY (group_id, interest_id)
);
CREATE INDEX group_interest_interest_idx ON group_interest (interest_id);

CREATE TABLE user_group (
    userid    INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    group_id  INT NOT NULL REFERENCES grouptable(group_id) ON DELETE CASCADE,
    role      VARCHAR(10) NOT NULL DEFAULT 'member' CHECK (role IN ('member', 'admin')),
    joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (userid, group_id)
);
CREATE INDEX user_group_group_idx ON user_group (group_id);

-- A waiting invitation to a private group. Accepting, declining or cancelling removes the row.
CREATE TABLE group_invite (
    group_id   INT NOT NULL REFERENCES grouptable(group_id) ON DELETE CASCADE,
    userid     INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    invited_by INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (group_id, userid),
    CHECK (userid <> invited_by)
);
CREATE INDEX group_invite_user_idx ON group_invite (userid);
CREATE INDEX group_invite_inviter_idx ON group_invite (invited_by);

CREATE TABLE grouppost (
    post_id   SERIAL PRIMARY KEY,
    group_id  INT NOT NULL REFERENCES grouptable(group_id) ON DELETE CASCADE,
    userid    INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    content   TEXT NOT NULL CHECK (BTRIM(content) <> ''),
    post_time TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX grouppost_group_time_idx ON grouppost (group_id, post_time DESC);
CREATE INDEX grouppost_time_idx       ON grouppost (post_time DESC, post_id DESC);   -- admin: newest posts

CREATE TABLE groupcomment (
    comment_id   SERIAL PRIMARY KEY,
    post_id      INT NOT NULL REFERENCES grouppost(post_id) ON DELETE CASCADE,
    userid       INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    content      TEXT NOT NULL CHECK (BTRIM(content) <> ''),
    comment_time TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX groupcomment_post_time_idx ON groupcomment (post_id, comment_time);
CREATE INDEX groupcomment_time_idx      ON groupcomment (comment_time DESC, comment_id DESC);   -- admin: newest comments

-- ------------------------------------------------------------
-- Events
-- ------------------------------------------------------------
CREATE TABLE event (
    event_id          SERIAL PRIMARY KEY,
    event_name        VARCHAR(100) NOT NULL,
    event_description TEXT NOT NULL DEFAULT '',
    event_date        DATE NOT NULL,
    event_time        TIME NOT NULL,
    group_id          INT NOT NULL REFERENCES grouptable(group_id) ON DELETE CASCADE,
    creator_id        INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    city_code         INT,
    postal_code       INT,
    capacity          INT CHECK (capacity IS NULL OR capacity > 0),   -- NULL = unlimited
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    reminders_sent_at TIMESTAMPTZ,                                    -- set once, when the reminders went out
    FOREIGN KEY (city_code) REFERENCES city(city_code),
    FOREIGN KEY (postal_code, city_code) REFERENCES neighborhood(postal_code, city_code)
);
CREATE INDEX event_group_date_idx ON event (group_id, event_date);

CREATE TABLE event_participation (
    userid   INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    event_id INT NOT NULL REFERENCES event(event_id) ON DELETE CASCADE,
    PRIMARY KEY (userid, event_id)
);
CREATE INDEX event_participation_event_idx ON event_participation (event_id);

-- People waiting for a place at a full event, first come first served (joined_at, then userid).
CREATE TABLE event_waitlist (
    userid    INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    event_id  INT NOT NULL REFERENCES event(event_id) ON DELETE CASCADE,
    joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (userid, event_id)
);
CREATE INDEX event_waitlist_queue_idx ON event_waitlist (event_id, joined_at, userid);

-- ------------------------------------------------------------
-- Ratings
-- ------------------------------------------------------------
CREATE TABLE user_rating (
    rater_id   INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    ratee_id   INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    rating     INT NOT NULL CHECK (rating BETWEEN 1 AND 5),
    comments   TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (rater_id, ratee_id),
    CHECK (rater_id <> ratee_id)
);
CREATE INDEX user_rating_ratee_idx ON user_rating (ratee_id);
CREATE INDEX user_rating_created_idx ON user_rating (created_at DESC, rater_id, ratee_id);   -- admin: newest ratings

-- ------------------------------------------------------------
-- Notifications
-- ------------------------------------------------------------
CREATE TABLE notification (
    notification_id SERIAL PRIMARY KEY,
    recipient_id    INT NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    notif_type      VARCHAR(50) NOT NULL
                    CHECK (notif_type IN ('friend_request', 'request_accepted', 'new_mail', 'event_created', 'content_removed',
                          'report_reviewed', 'event_cancelled', 'event_reminder', 'waitlist_promoted',
                          'group_admin', 'group_invite')),
    message         TEXT NOT NULL,
    url             VARCHAR(255) NOT NULL DEFAULT '',
    is_read         BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX notification_recipient_idx ON notification (recipient_id, is_read, created_at DESC);

-- ------------------------------------------------------------
-- Admin activity log (who did what in the admin panel)
-- ------------------------------------------------------------
CREATE TABLE admin_log (
    log_id       SERIAL PRIMARY KEY,
    admin_id     INT REFERENCES users(userid) ON DELETE SET NULL,
    admin_name   VARCHAR(50)  NOT NULL,                  -- kept even if the account is deleted later
    action       VARCHAR(40)  NOT NULL,
    target_type  VARCHAR(20)  NOT NULL,
    target_id    INT,
    target_label VARCHAR(150) NOT NULL DEFAULT '',
    details      VARCHAR(250) NOT NULL DEFAULT '',
    created_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);
CREATE INDEX admin_log_created_idx ON admin_log (created_at DESC, log_id DESC);

-- ------------------------------------------------------------
-- Rate limiting (wrong passwords, wrong codes, mail/post/search limits)
-- One row per counter; finished rows are deleted now and then by the app.
-- ------------------------------------------------------------
CREATE TABLE rate_limit (
    limit_key  VARCHAR(80)  PRIMARY KEY,                  -- hashed (what, who, where)
    hits       INT          NOT NULL,
    expires_at TIMESTAMPTZ  NOT NULL
);
CREATE INDEX rate_limit_expires_idx ON rate_limit (expires_at);

-- ------------------------------------------------------------
-- Reports (a member reports a person, post, comment, group or event; admins review them)
-- ------------------------------------------------------------
CREATE TABLE report (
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
CREATE UNIQUE INDEX report_one_open_idx ON report (reporter_id, target_type, target_id) WHERE status = 'open';
CREATE INDEX report_queue_idx  ON report (status, created_at, report_id);     -- the admin queue
CREATE INDEX report_target_idx ON report (target_type, target_id);            -- reports about the same thing

-- ------------------------------------------------------------
-- Blocks (quiet and mutual: neither person can find, write to or befriend the other)
-- ------------------------------------------------------------
CREATE TABLE user_block (
    blocker_id INT          NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    blocked_id INT          NOT NULL REFERENCES users(userid) ON DELETE CASCADE,
    created_at TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (blocker_id, blocked_id),
    CHECK (blocker_id <> blocked_id)
);
CREATE INDEX user_block_blocked_idx ON user_block (blocked_id);   -- "did they block me?" checks

-- ------------------------------------------------------------
-- Email change (one waiting request per person; the new address must prove itself with a code)
-- ------------------------------------------------------------
CREATE TABLE email_change (
    userid     INT PRIMARY KEY REFERENCES users(userid) ON DELETE CASCADE,
    new_email  VARCHAR(100) NOT NULL,
    code_hash  VARCHAR(64)  NOT NULL,        -- the code itself is never stored
    expires_at TIMESTAMPTZ  NOT NULL,
    sent_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);