# SPDX-License-Identifier: MIT
# Copyright (c) 2026 salakis
"""Errors raised while reading a disc image."""

from __future__ import annotations


class MediaError(Exception):
    """The image could not be read as a KIWI map medium."""


class MediaFormatError(MediaError):
    """The image is not a readable UDF 1.02 / ISO 9660 bridge."""


class UnsupportedMedia(MediaError):
    """The media is readable but matches no supported media profile.

    ``details`` carries what the profile rules saw so a caller can print a
    diagnostic instead of only a one-line message.
    """

    def __init__(self, message: str, details: dict | None = None) -> None:
        super().__init__(message)
        self.details = details or {}


class SourceOverwriteError(MediaError):
    """The destination names a source image, which is read-only input.

    ``image`` is the source the destination resolves to, so a caller can
    report both names.
    """

    def __init__(self, message: str, image: str = "") -> None:
        super().__init__(message)
        self.image = image


class RecordFormatError(MediaError):
    """A map record does not follow its documented layout."""


class UnsupportedRecord(MediaError):
    """A map record uses a feature outside the documented record subset."""
