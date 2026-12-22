"""Mail providers. Implement :class:`Mailer` to send e-mails another way."""

from .base import Attachment, InlineImage, Mailer

__all__ = ["Attachment", "InlineImage", "Mailer"]
