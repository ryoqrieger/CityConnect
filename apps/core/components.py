"""
Project-wide constants. Import from here instead of repeating magic values.
"""

# --- Database ---------------------------------------------------------------
DB_CONNECT_TIMEOUT = 10  # seconds to wait when opening a connection

# --- Timing ------------------------------------------------------------------
PREFETCH_CACHE_SECONDS = 3  # a page the browser loads ahead of a click may be reused for this long, no more
SLOW_REQUEST_MS = 1000  # a request slower than this is written to the log with its database numbers

# --- Rate limiting -----------------------------------------------------------
RATE_LIMIT_CLEANUP_ONE_IN = 50  # about one rate-limit write in 50 also deletes old, finished counters

# Tables created by schema/schema.sql, in the order they are listed by check_db
DB_TABLES = (
    'city', 'neighborhood', 'users', 'interest', 'user_interest',
    'friendship', 'friendrequest', 'mail',
    'grouptable', 'group_interest', 'user_group', 'group_invite', 'grouppost', 'groupcomment',
    'event', 'event_participation', 'event_waitlist', 'user_rating', 'notification',
    'admin_log', 'rate_limit', 'report', 'user_block', 'email_change',
)
# Tables created by Django itself (`migrate` and `createcachetable`)
DJANGO_TABLES = ('django_session', 'django_cache')

# --- Choices (must match the CHECK constraints in schema/schema.sql) --------
GENDER_CHOICES = ('Male', 'Female', 'Other')
FRIEND_REQUEST_STATUSES = ('pending', 'accepted', 'declined')
GROUP_ROLES = ('member', 'admin')
GROUP_INVITES_SHOWN = 100                  # waiting invitations listed on one page
GROUP_INVITE_RATE_MAX = 30                 # invitations one admin may send ...
GROUP_INVITE_RATE_WINDOW = 3600            # ... per hour
MATCH_SCOPES = ('city', 'neighborhood', 'mutual')
PEOPLE_SUGGESTIONS_SHOWN = 4   # "People you may know" on the dashboard
MUTUAL_NAMES_SHOWN = 3         # mutual friends named next to a count

# --- Pagination (rows per page) ---------------------------------------------
MATCHES_PER_PAGE = 10
FRIENDS_PER_PAGE = 10
REQUESTS_PER_PAGE = 10
MAIL_PER_PAGE = 15
MAIL_SEARCH_MAX = 100       # characters of a mail search
MAIL_BULK_MAX = 100         # mails one bulk action may touch
NOTIFICATIONS_PER_PAGE = 15
ADMIN_PER_PAGE = 10
GROUPS_PER_PAGE = 9
POSTS_PER_PAGE = 10
PAGE_WINDOW = 2  # page links shown on each side of the current page

# --- Ratings ----------------------------------------------------------------
RATING_MIN = 1
RATING_MAX = 5

# --- Chat -------------------------------------------------------------------
MAIL_SUBJECT_MAX = 150
MAIL_BODY_MAX = 5000
MAIL_RATE_MAX = 10        # mails allowed ...
MAIL_RATE_WINDOW = 60     # ... per this many seconds
MAIL_FRIEND_CHOICES = 500  # friends offered as suggestions in the To box

# --- Avatars (stored in the database, not on disk) --------------------------
AVATAR_MAX_UPLOAD_BYTES = 2 * 1024 * 1024  # reject uploads bigger than 2 MB
AVATAR_SIZE_PX = 256                        # stored image is resized to 256x256
AVATAR_ALLOWED_TYPES = frozenset({'JPEG', 'PNG', 'WEBP'})
AVATAR_MAX_PIXELS = 16_000_000              # reject images with more pixels (decompression bombs)
AVATAR_JPEG_QUALITY = 85

# --- Profiles ---------------------------------------------------------------
BIO_MAX_LENGTH = 500

# --- Login sessions ---------------------------------------------------------
SESSION_USER_KEY = 'user_id'          # session key holding the logged-in user id
SESSION_FINGERPRINT_KEY = 'pw_fp'     # changes when the password changes (logs out other devices)
USERNAME_MIN_LENGTH = 3
USERNAME_MAX_LENGTH = 30

# --- Signup verification ----------------------------------------------------
SESSION_SIGNUP_KEY = 'signup_pending'  # session key holding the not-yet-verified signup
OTP_LENGTH = 6
OTP_MAX_ATTEMPTS = 5                   # wrong codes allowed before the signup is cancelled

# --- Groups -----------------------------------------------------------------
GROUP_NAME_MAX = 100
GROUP_DESC_MAX = 500
POST_MAX_LENGTH = 1000
COMMENT_MAX_LENGTH = 500
GROUP_MEMBERS_SHOWN = 12
MEMBERS_PER_PAGE = 15
GROUP_WRITE_RATE_MAX = 10    # posts + comments allowed ...
GROUP_WRITE_RATE_WINDOW = 60  # ... per this many seconds

# --- Live sidebar badges ----------------------------------------------------
BADGE_POLL_SECONDS = 60  # how often an open tab asks for fresh badge counts (read by static/js/badges.js)

# --- Notifications ----------------------------------------------------------
# Must match the CHECK constraint on notification.notif_type in schema/schema.sql
NOTIFICATION_TYPES = ('friend_request', 'request_accepted', 'new_mail', 'event_created', 'content_removed',
                      'report_reviewed', 'event_cancelled', 'event_reminder', 'waitlist_promoted',
                      'group_admin', 'group_invite')
NOTIFICATION_SUBJECT_SHOWN = 60  # characters of a mail subject shown in its notification

# --- Events -----------------------------------------------------------------
EVENTS_PER_PAGE = 9
EVENT_DEFAULT_MINUTES = 60  # length written into the calendar file (events have no end time)
EVENT_REMINDER_HOURS = 24  # people going to an event are reminded this long before it starts
EVENT_NAME_MAX = 100
EVENT_DESC_MAX = 1000
EVENT_CAPACITY_MAX = 10000
EVENT_ATTENDEES_SHOWN = 24   # people listed on an event page
GROUP_EVENTS_SHOWN = 5       # upcoming events listed on a group page
EVENT_CREATE_RATE_MAX = 5    # events a person may create ...
EVENT_CREATE_RATE_WINDOW = 600  # ... per this many seconds

# --- Ratings ----------------------------------------------------------------
REVIEWS_PER_PAGE = 10
RATING_COMMENT_MAX = 500
RATING_RATE_MAX = 20         # ratings a person may save ...
RATING_RATE_WINDOW = 3600    # ... per this many seconds

# --- Search -----------------------------------------------------------------
SEARCH_MIN_LENGTH = 2
SEARCH_MAX_LENGTH = 50
SEARCH_PEOPLE_PER_PAGE = 12
SEARCH_GROUPS_PER_PAGE = 9
SEARCH_PREVIEW = 6           # results per kind on the "All" tab
SEARCH_RATE_MAX = 30         # searches allowed ...
SEARCH_RATE_WINDOW = 60      # ... per this many seconds

# --- Admin panel ---------------------------------------------------------------
ADMIN_USERS_PER_PAGE = 20
ADMIN_NEW_DAYS = 7             # "new" users look back this many days
ADMIN_CHART_DAYS = 30          # days shown by the dashboard charts
ADMIN_SEARCH_MAX = 50
ADMIN_ACTION_RATE_MAX = 30     # admin actions allowed ...
ADMIN_ACTION_RATE_WINDOW = 60  # ... per this many seconds
ADMIN_ROWS_PER_PAGE = 20       # rows on each moderation list
ADMIN_REASON_MAX = 200         # characters of the optional reason an admin can give
ADMIN_EXCERPT = 140            # characters of a post / comment / rating comment shown in a list
ADMIN_RECENT_SHOWN = 5          # entries of the activity log shown on the admin dashboard

# --- Reports ------------------------------------------------------------------
REPORT_KINDS = ('user', 'post', 'comment', 'group', 'event')   # what can be reported (not mail: that is private)
REPORT_REASONS = (('spam', 'Spam or advertising'), ('harassment', 'Harassment or bullying'),
                  ('inappropriate', 'Inappropriate content'), ('other', 'Something else'))
REPORT_DETAILS_MAX = 500        # characters of the optional details a reporter can add
REPORT_NOTE_MAX = 200           # characters of the optional note an admin can add
REPORT_RATE_MAX = 10            # reports a person may file ...
REPORT_RATE_WINDOW = 86400      # ... per this many seconds (one day)
REPORT_EXCERPT = 300            # characters of the reported text that are saved with the report
REPORT_LABEL = 150              # characters of the reported thing's name that are saved with the report

# --- Blocking and privacy ----------------------------------------------------
BLOCK_RATE_MAX = 30        # blocks per person ...
BLOCK_RATE_WINDOW = 3600   # ... per this many seconds (one hour)
BLOCK_LIST_MAX = 500       # most people one account can keep blocked
BLOCKS_PER_PAGE = 10
PROFILE_VISIBILITY_CHOICES = (('everyone', 'Everyone on CityConnect'), ('friends', 'My friends only'))
MAIL_FROM_CHOICES = (('friends', 'My friends'), ('nobody', 'Nobody'))

# --- Account settings ----------------------------------------------------------
DATA_EXPORT_RATE_MAX = 3        # data downloads per person ...
DATA_EXPORT_RATE_WINDOW = 3600  # ... per hour
EMAIL_MAX_LENGTH = 100