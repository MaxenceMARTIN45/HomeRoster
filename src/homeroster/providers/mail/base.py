"""The mail contract: send a multipart e-mail (text + HTML with inline images)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, ClassVar

from ..base import Health


@dataclass(frozen=True)
class InlineImage:
    """An image of the HTML part: linked by its public ``url`` when it has one, otherwise attached and
    referenced as ``<img src="cid:{cid}">``."""

    cid: str
    data: bytes
    subtype: str = "png"
    url: str = ""

    @property
    def src(self) -> str:
        return self.url or f"cid:{self.cid}"


@dataclass(frozen=True)
class Attachment:
    """A file attached to the e-mail."""

    filename: str
    data: bytes


class Mailer(ABC):
    provider_name: ClassVar[str] = ""
    label: ClassVar[str] = "E-mail"

    def __init__(self, options: dict[str, Any]):
        self.options = options

    @property
    @abstractmethod
    def admin_address(self) -> str:
        """Where alerts and test e-mails go."""

    @abstractmethod
    def configured(self) -> bool: ...

    @abstractmethod
    async def send(self, to: str, subject: str, html: str, text: str,
                   images: list[InlineImage] | tuple[InlineImage, ...] = (),
                   attachments: list[Attachment] | tuple[Attachment, ...] = (), sender: str = "") -> None:
        """``sender``: the sender's name, unless the options set one."""

    @abstractmethod
    async def health(self) -> Health: ...
