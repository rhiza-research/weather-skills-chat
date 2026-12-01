import logging
import time
from typing import Optional

from open_webui.env import SRC_LOG_LEVELS
from open_webui.internal.db import Base, get_db
from open_webui.utils.tokens import generate_token, hash_token
from sqlalchemy import BigInteger, Column, Text
from sqlalchemy.exc import IntegrityError

log = logging.getLogger(__name__)
log.setLevel(SRC_LOG_LEVELS["MODELS"])

RESET_TTL_SECONDS = 60 * 60
# A new link for the same account is refused for this long, so the form
# cannot be used to flood someone's inbox.
RESET_COOLDOWN_SECONDS = 60


class PasswordReset(Base):
    __tablename__ = "password_reset"

    # One row per user: issuing a new link replaces the old one.
    user_id = Column(Text, primary_key=True)
    token_hash = Column(Text, nullable=False, unique=True)
    expires_at = Column(BigInteger, nullable=False)
    created_at = Column(BigInteger, nullable=False)


class PasswordResetTable:
    def issue(self, user_id: str) -> Optional[tuple[str, int]]:
        """Return (token, expires_at), or None while the cooldown is running."""
        now = int(time.time())
        token = generate_token()
        values = {
            "token_hash": hash_token(token),
            "expires_at": now + RESET_TTL_SECONDS,
            "created_at": now,
        }
        with get_db() as db:
            # The cooldown check and the write are one UPDATE, so parallel
            # requests can't all see an old row and each send a link.
            replaced = (
                db.query(PasswordReset)
                .filter(
                    PasswordReset.user_id == user_id,
                    PasswordReset.created_at <= now - RESET_COOLDOWN_SECONDS,
                )
                .update(values)
            )
            if not replaced:
                if db.get(PasswordReset, user_id):
                    return None
                db.add(PasswordReset(user_id=user_id, **values))
            try:
                db.commit()
            except IntegrityError:
                # A parallel request inserted this user's row first.
                db.rollback()
                return None
        return token, values["expires_at"]

    def revoke(self, user_id: str) -> None:
        """Drop the user's pending link, e.g. after their password or email changes."""
        with get_db() as db:
            db.query(PasswordReset).filter_by(user_id=user_id).delete()
            db.commit()

    def consume(self, token: str) -> Optional[str]:
        """Use up a token. Returns its user id once; None if unknown, expired or used."""
        token_hash = hash_token(token or "")
        with get_db() as db:
            row = db.query(PasswordReset).filter_by(token_hash=token_hash).first()
            if not row:
                return None
            user_id, expired = row.user_id, row.expires_at < int(time.time())
            # Delete by hash so two requests with the same token cannot both win.
            deleted = db.query(PasswordReset).filter_by(token_hash=token_hash).delete()
            db.commit()
            return user_id if deleted == 1 and not expired else None


PasswordResets = PasswordResetTable()
