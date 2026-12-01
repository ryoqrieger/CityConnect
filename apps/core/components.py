"""
Project-wide constants. Import from here instead of repeating magic values.
"""

# --- Database ---------------------------------------------------------------
DB_CONNECT_TIMEOUT = 10  # seconds to wait when opening a connection

# Tables created by schema/schema.sql, in the order they are listed by check_db
DB_TABLES = (
    'city', 'neighborhood', 'users', 'interest', 'user_interest',
    'friendship', 'friendrequest', 'message',
    'grouptable', 'group_interest', 'user_group', 'grouppost', 'groupcomment',
    'event', 'event_participation', 'user_rating', 'notification',
)
# Tables created by Django itself (`migrate` and `createcachetable`)
DJANGO_TABLES = ('django_session', 'django_cache')

# --- Choices (must match the CHECK constraints in schema/schema.sql) --------
GENDER_CHOICES = ('Male', 'Female', 'Other')
FRIEND_REQUEST_STATUSES = ('pending', 'accepted', 'declined')
GROUP_ROLES = ('member', 'admin')
MATCH_SCOPES = ('city', 'neighborhood')

# --- Pagination (rows per page) ---------------------------------------------
MATCHES_PER_PAGE = 10
FRIENDS_PER_PAGE = 10
REQUESTS_PER_PAGE = 10
MESSAGES_PER_PAGE = 50
ADMIN_PER_PAGE = 10
GROUPS_PER_PAGE = 9
POSTS_PER_PAGE = 10
PAGE_WINDOW = 2  # page links shown on each side of the current page

# --- Ratings ----------------------------------------------------------------
RATING_MIN = 1
RATING_MAX = 5

# --- Chat -------------------------------------------------------------------
CHAT_POLL_SECONDS = 4
MESSAGE_MAX_LENGTH = 2000
MESSAGE_RATE_MAX = 20       # messages allowed ...
MESSAGE_RATE_WINDOW = 10    # ... per this many seconds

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